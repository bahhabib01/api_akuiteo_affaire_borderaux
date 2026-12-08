"""Options de requête OData v4 appliquées en mémoire : $filter, $select, $orderby, $top, $skip, $count.

$filter accepte : eq ne gt ge lt le, and / or / not, parenthèses,
contains / startswith / endswith, littéraux 'texte' (apostrophe doublée ''), nombres, true/false/null,
dates (2025-04-03).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

Row = dict[str, Any]
Predicate = Callable[[Row], bool]


class ODataQueryError(ValueError):
    pass


_TOKEN_RE = re.compile(
    r"\s*(?:"
    r"(?P<str>'(?:[^']|'')*')"
    r"|(?P<date>\d{4}-\d{2}-\d{2}(?:T[0-9:.]+Z?)?)(?![\w.])"
    r"|(?P<num>-?\d+(?:\.\d+)?)(?![\w.])"
    r"|(?P<lp>\()|(?P<rp>\))|(?P<comma>,)"
    r"|(?P<word>[A-Za-z_][A-Za-z0-9_]*)"
    r")"
)
COMPARATORS = {"eq", "ne", "gt", "ge", "lt", "le"}
FUNCTIONS = {"contains", "startswith", "endswith"}


@dataclass
class Tok:
    kind: str
    value: Any


def tokenize(text: str) -> list[Tok]:
    pos, out = 0, []
    text = text.strip()
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise ODataQueryError(f"$filter invalide près de : « {text[pos:pos + 25]} »")
        pos = m.end()
        kind = m.lastgroup
        raw = m.group(kind)
        if kind == "str":
            out.append(Tok("lit", raw[1:-1].replace("''", "'")))
        elif kind == "date":
            out.append(Tok("lit", raw))
        elif kind == "num":
            out.append(Tok("lit", float(raw) if "." in raw else int(raw)))
        elif kind == "word":
            low = raw.lower()
            if low in {"true", "false"}:
                out.append(Tok("lit", low == "true"))
            elif low == "null":
                out.append(Tok("lit", None))
            elif low in COMPARATORS | {"and", "or", "not"} | FUNCTIONS:
                out.append(Tok(low, low))
            else:
                out.append(Tok("field", raw))
        else:
            out.append(Tok(kind, raw))
    return out


def _cmp(op: str, a: Any, b: Any) -> bool:
    if op == "eq":
        return a == b
    if op == "ne":
        return a != b
    if a is None or b is None:
        return False
    try:
        return {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op]
    except TypeError:
        return {"gt": str(a) > str(b), "ge": str(a) >= str(b), "lt": str(a) < str(b), "le": str(a) <= str(b)}[op]


class _Parser:
    def __init__(self, toks: list[Tok], fields: set[str], key: str | None = None):
        self.t, self.i, self.fields, self.key = toks, 0, fields, key
        self.key_equalities: list[tuple[str, Any]] = []
        self.has_or = False

    def peek(self) -> Tok | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, kind: str | None = None) -> Tok:
        tok = self.peek()
        if tok is None or (kind and tok.kind != kind):
            raise ODataQueryError(f"$filter invalide : « {kind or 'expression'} » attendu")
        self.i += 1
        return tok

    def parse(self) -> Predicate:
        pred = self.or_()
        if self.peek() is not None:
            raise ODataQueryError(f"$filter invalide : élément inattendu « {self.peek().value} »")
        return pred

    def or_(self) -> Predicate:
        left = self.and_()
        while self.peek() and self.peek().kind == "or":
            self.take()
            self.has_or = True
            right = self.and_()
            left = (lambda l, r: lambda row: l(row) or r(row))(left, right)
        return left

    def and_(self) -> Predicate:
        left = self.not_()
        while self.peek() and self.peek().kind == "and":
            self.take()
            right = self.not_()
            left = (lambda l, r: lambda row: l(row) and r(row))(left, right)
        return left

    def not_(self) -> Predicate:
        if self.peek() and self.peek().kind == "not":
            self.take()
            inner = self.not_()
            self.has_or = True  # une négation empêche l’optimisation par clé
            return lambda row: not inner(row)
        return self.primary()

    def field(self) -> str:
        name = self.take("field").value
        if name not in self.fields:
            raise ODataQueryError(f"Champ inconnu dans $filter : {name}")
        return name

    def primary(self) -> Predicate:
        tok = self.peek()
        if tok is None:
            raise ODataQueryError("$filter incomplet")
        if tok.kind == "lp":
            self.take()
            inner = self.or_()
            self.take("rp")
            return inner
        if tok.kind in FUNCTIONS:
            fn = self.take().kind
            self.take("lp")
            name = self.field()
            self.take("comma")
            lit = self.take("lit").value
            self.take("rp")
            needle = str(lit).lower()
            ops = {
                "contains": lambda v: needle in v,
                "startswith": lambda v: v.startswith(needle),
                "endswith": lambda v: v.endswith(needle),
            }[fn]
            return lambda row: ops(str(row.get(name) or "").lower())
        name = self.field()
        op_tok = self.take()
        if op_tok.kind not in COMPARATORS:
            raise ODataQueryError(f"Opérateur inconnu après {name} : « {op_tok.value} »")
        lit = self.take("lit").value
        if name == self.key and isinstance(lit, str):
            lit = lit.strip()  # numéro saisi dans SMI : espaces parasites ignorés
        if op_tok.kind == "eq":
            self.key_equalities.append((name, lit))
        op = op_tok.kind
        return lambda row: _cmp(op, row.get(name), lit)


@dataclass
class ODataQuery:
    predicate: Predicate | None = None
    select: list[str] | None = None
    orderby: list[tuple[str, bool]] | None = None
    top: int | None = None
    skip: int = 0
    count: bool = False
    key_value: Any = None  # valeur de la clé si $filter est « Clé eq 'x' » (optimisation)

    def apply(self, rows: list[Row]) -> tuple[list[Row], int]:
        if self.predicate:
            rows = [r for r in rows if self.predicate(r)]
        total = len(rows)
        for name, desc in reversed(self.orderby or []):
            rows = sorted(rows, key=lambda r: (r.get(name) is None, r.get(name)), reverse=desc)
        rows = rows[self.skip:]
        if self.top is not None:
            rows = rows[: self.top]
        if self.select:
            rows = [{k: r.get(k) for k in self.select} for r in rows]
        return rows, total


def _int(name: str, raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    if not raw.isdigit():
        raise ODataQueryError(f"{name} doit être un entier positif")
    return int(raw)


def parse_query(params: dict[str, str], fields: list[str], key: str) -> ODataQuery:
    known = set(fields)
    q = ODataQuery()
    if params.get("$filter"):
        p = _Parser(tokenize(params["$filter"]), known, key)
        q.predicate = p.parse()
        if not p.has_or:
            keys = [v for f, v in p.key_equalities if f == key]
            if len(keys) == 1:
                q.key_value = keys[0]
    if params.get("$select"):
        sel = [s.strip() for s in params["$select"].split(",") if s.strip()]
        unknown = [s for s in sel if s not in known]
        if unknown:
            raise ODataQueryError(f"Champ inconnu dans $select : {', '.join(unknown)}")
        q.select = sel
    if params.get("$orderby"):
        q.orderby = []
        for part in params["$orderby"].split(","):
            bits = part.split()
            if not bits or bits[0] not in known or (len(bits) > 1 and bits[1].lower() not in {"asc", "desc"}):
                raise ODataQueryError(f"$orderby invalide : « {part.strip()} »")
            q.orderby.append((bits[0], len(bits) > 1 and bits[1].lower() == "desc"))
    q.top = _int("$top", params.get("$top"))
    q.skip = _int("$skip", params.get("$skip")) or 0
    q.count = str(params.get("$count", "")).lower() == "true"
    return q
