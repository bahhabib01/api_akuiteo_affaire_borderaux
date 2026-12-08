"""Bordereau de prix : aplatit les devis Akuiteo en lignes au format NAV Bordereau_de_prix.

NAV : une ligne de planning facturable (Job Planning Line) par article du devis.
Akuiteo : un devis (quotation) contient des lignes (lines), chacune rattachée à une affaire (projectId),
éventuellement à une phase (phase.code) et à un article (item.reference).
"""
from __future__ import annotations

import base64
from typing import Any


def _etag(quote: dict[str, Any], line: dict[str, Any]) -> str:
    """ETag faible, stable tant que le devis n’est pas modifié (même forme que NAV : W/"...")."""
    stamp = (quote.get("changeTracking") or {}).get("modificationTime") or ""
    raw = f"{quote.get('id')};{line.get('id')};{stamp}".encode()
    return 'W/"' + base64.b64encode(raw).decode() + '"'


def quotation_lines(quotes: list[dict[str, Any]], project_id: str, states: list[str]) -> list[dict[str, Any]]:
    """Lignes des devis retenus (état dans `states`) qui portent sur l’affaire, dans l’ordre devis puis rang."""
    rows: list[dict[str, Any]] = []
    for q in sorted(quotes, key=lambda x: str(x.get("number") or x.get("id") or "")):
        if states and str(q.get("state") or "").upper() not in states:
            continue
        header = {k: v for k, v in q.items() if k not in ("lines", "expenseLines", "linesHierarchy")}
        for line in sorted(q.get("lines") or [], key=lambda l: l.get("rankNumber") or 0):
            if (line.get("projectId") or q.get("projectId")) != project_id:
                continue
            rows.append({
                **line,
                "quotation": header,
                "_etag": _etag(q, line),
                "_type": "Item" if line.get("itemId") else "Text",
            })
    return rows
