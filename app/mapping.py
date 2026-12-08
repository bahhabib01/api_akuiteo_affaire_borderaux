"""Moteur de mapping déclaratif : objet Akuiteo -> enregistrement au format NAV/SMI.

Le mapping est décrit dans un fichier YAML (voir mapping/fds_projet_smi.yaml) :
  - source    : chemin dans l’objet Akuiteo (ex. "customer.code"), ou liste de chemins de repli
  - const     : valeur fixe
  - template  : chaîne avec des chemins entre accolades, ex. "FONDAW2K\\{manager.code}"
  - transform : liste de transformations appliquées dans l’ordre
  - type      : string | number | boolean | date  (fixe aussi la valeur par défaut NAV)
  - default   : valeur si la source est vide
  - status    : confirmé | à confirmer | à compléter  (documentation, exposé sur /mapping)
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

log = logging.getLogger("mapping")

NAV_EMPTY_DATE = "0001-01-01"


def _paris():
    """Fuseau Europe/Paris. Sous Windows, il faut le paquet tzdata (pip install tzdata)."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        return ZoneInfo("Europe/Paris")
    except ZoneInfoNotFoundError as exc:  # pragma: no cover
        raise RuntimeError("Fuseau Europe/Paris introuvable : installez le paquet tzdata (pip install tzdata)") from exc


PARIS = _paris()  # chargé au démarrage : erreur claire immédiate plutôt que des dates vides  # valeur renvoyée par NAV pour une date vide
TYPE_DEFAULTS: dict[str, Any] = {"string": "", "number": 0, "boolean": False, "date": NAV_EMPTY_DATE}
STATUSES = {"confirmé", "à confirmer", "à compléter"}
_TEMPLATE_RE = re.compile(r"\{([^{}]+)\}")


class MappingError(ValueError):
    pass


class _YamlLoader(yaml.SafeLoader):
    """YAML sans les booléens YAML 1.1 (yes/no/on/off) : sinon la clé NAV « No » deviendrait False."""


_YamlLoader.yaml_implicit_resolvers = {
    k: [r for r in v if r[0] != "tag:yaml.org,2002:bool"] for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_YamlLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


# ---------------------------------------------------------------------------- utilitaires
def get_path(obj: Any, path: str) -> Any:
    """Lit "a.b.c" dans un dict ; tolère les None et les données personnalisées {"value": x}."""
    cur = obj
    for part in path.split("."):
        if cur is None:
            return None
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if idx < len(cur) else None
        else:
            return None
    if isinstance(cur, dict) and set(cur) <= {"value", "label", "code", "id"} and "value" in cur:
        cur = cur["value"]
    return cur


def is_empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "") or v == [] or v == {}


def _to_date(v: Any) -> str | None:
    if is_empty(v):
        return None
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d")
    s = str(v)
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        # Akuiteo envoie les dates en UTC (ex. 2025-12-31T23:00:00.000+00:00 = 1er janvier à Paris).
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(PARIS)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            return m.group(1)
    if s.isdigit():  # timestamp en millisecondes
        return datetime.fromtimestamp(int(s) / 1000, tz=timezone.utc).astimezone(PARIS).strftime("%Y-%m-%d")
    return None


def _to_number(v: Any) -> int | float | None:
    if is_empty(v) or isinstance(v, bool):
        return None
    try:
        f = float(str(v).replace(",", ".").replace(" ", ""))
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def _to_bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if is_empty(v):
        return None
    return str(v).strip().lower() in {"1", "true", "oui", "yes", "y", "o", "vrai"}


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


TRANSFORMS: dict[str, Callable[[Any], Any]] = {
    "str": lambda v: v if v is None else str(v),
    "strip": lambda v: v.strip() if isinstance(v, str) else v,
    "upper": lambda v: v.upper() if isinstance(v, str) else v,
    "lower": lambda v: v.lower() if isinstance(v, str) else v,
    "no_accents": lambda v: _strip_accents(v) if isinstance(v, str) else v,
    "date": _to_date,
    "number": _to_number,
    "bool": _to_bool,
    "join_pipe": lambda v: "|".join(map(str, v)) if isinstance(v, list) else v,
}


# ---------------------------------------------------------------------------- spécification
@dataclass
class FieldSpec:
    name: str
    type: str = "string"
    sources: list[str] = field(default_factory=list)
    const: Any = None
    has_const: bool = False
    template: str | None = None
    transforms: list[tuple[str, Any]] = field(default_factory=list)
    default: Any = None
    max_length: int | None = None
    status: str = "à confirmer"
    note: str = ""


@dataclass
class EntityMapping:
    entity_set: str
    key: str
    fields: list[FieldSpec]
    value_maps: dict[str, dict[str, Any]]

    # ---------------------------------------------------------------- application
    def _value_map(self, name: str, v: Any) -> Any:
        table = self.value_maps[name]
        if v is None:
            return table.get("__null__", table.get("__default__"))
        key = str(v)
        for candidate in (key, key.upper(), key.lower()):
            if candidate in table:
                return table[candidate]
        return table.get("__default__", v)

    def _apply(self, spec: FieldSpec, src: dict[str, Any]) -> Any:
        if spec.has_const and spec.const is not None:
            return spec.const  # constante renvoyée telle quelle (ex. " " pour Blocked, comme NAV)
        if spec.has_const:
            value: Any = None
        elif spec.template is not None:
            parts = {p: get_path(src, p) for p in _TEMPLATE_RE.findall(spec.template)}
            value = None if any(is_empty(x) for x in parts.values()) else _TEMPLATE_RE.sub(
                lambda m: str(parts[m.group(1)]), spec.template
            )
        else:
            value = None
            for path in spec.sources:
                value = get_path(src, path)
                if not is_empty(value):
                    break
        for name, arg in spec.transforms:
            value = self._value_map(arg, value) if name == "map" else TRANSFORMS[name](value)
        value = self._coerce(spec, value)
        if spec.max_length and isinstance(value, str):
            value = value[: spec.max_length]
        return value

    @staticmethod
    def _coerce(spec: FieldSpec, value: Any) -> Any:
        fallback = spec.default if spec.default is not None else TYPE_DEFAULTS[spec.type]
        if is_empty(value):
            return fallback
        if spec.type == "string":
            return value if isinstance(value, str) else str(value)
        if spec.type == "number":
            n = _to_number(value)
            return fallback if n is None else n
        if spec.type == "boolean":
            b = _to_bool(value)
            return fallback if b is None else b
        if spec.type == "date":
            d = _to_date(value)
            return fallback if d is None else d
        return value  # pragma: no cover

    def map_one(self, src: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for spec in self.fields:
            try:
                out[spec.name] = self._apply(spec, src)
            except Exception:  # un champ en erreur ne doit pas bloquer tout le flux
                log.exception("Erreur de mapping du champ %s pour %s", spec.name, src.get("id"))
                out[spec.name] = spec.default if spec.default is not None else TYPE_DEFAULTS[spec.type]
        return out

    def map_many(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [self.map_one(i) for i in items]

    def summary(self) -> dict[str, Any]:
        return {
            "entity_set": self.entity_set,
            "key": self.key,
            "fields": [
                {
                    "name": f.name,
                    "type": f.type,
                    "source": ("const: " + repr(f.const)) if f.has_const else (f.template or " | ".join(f.sources) or None),
                    "status": f.status,
                    "note": f.note,
                }
                for f in self.fields
            ],
            "counts": {s: sum(1 for f in self.fields if f.status == s) for s in sorted(STATUSES)},
        }


# ---------------------------------------------------------------------------- chargement
def load_mapping(path: str | Path) -> EntityMapping:
    raw = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=_YamlLoader)  # noqa: S506 (SafeLoader)
    if not isinstance(raw, dict) or "fields" not in raw:
        raise MappingError(f"{path} : clé 'fields' manquante")
    value_maps = {k: {str(kk): vv for kk, vv in (v or {}).items()} for k, v in (raw.get("value_maps") or {}).items()}
    specs: list[FieldSpec] = []
    for name, conf in raw["fields"].items():
        conf = conf or {}
        spec = FieldSpec(name=name)
        spec.type = conf.get("type", "string")
        if spec.type not in TYPE_DEFAULTS:
            raise MappingError(f"{name} : type inconnu '{spec.type}'")
        if "const" in conf:
            spec.const, spec.has_const = conf["const"], True
        spec.template = conf.get("template")
        src = conf.get("source")
        spec.sources = [src] if isinstance(src, str) else list(src or [])
        if not (spec.has_const or spec.template or spec.sources):
            spec.has_const, spec.const = True, None  # champ non alimenté : valeur par défaut NAV
        for t in conf.get("transform", []) or []:
            if isinstance(t, str) and t.startswith("map:"):
                table = t.split(":", 1)[1]
                if table not in value_maps:
                    raise MappingError(f"{name} : table de correspondance '{table}' absente de value_maps")
                spec.transforms.append(("map", table))
            elif t in TRANSFORMS:
                spec.transforms.append((t, None))
            else:
                raise MappingError(f"{name} : transformation inconnue '{t}'")
        spec.default = conf.get("default")
        spec.max_length = conf.get("max_length")
        spec.status = conf.get("status", "à confirmer")
        if spec.status not in STATUSES:
            raise MappingError(f"{name} : statut '{spec.status}' invalide ({', '.join(sorted(STATUSES))})")
        spec.note = conf.get("note", "")
        specs.append(spec)
    m = EntityMapping(raw.get("entity_set", "FDS_PROJET_SMI"), raw.get("key", "No"), specs, value_maps)
    if m.key not in {f.name for f in specs}:
        raise MappingError(f"La clé '{m.key}' n’est pas un champ du mapping")
    c = m.summary()["counts"]
    log.info("Mapping %s chargé : %d champs (%s)", m.entity_set, len(specs), ", ".join(f"{k} {v}" for k, v in c.items()))
    return m
