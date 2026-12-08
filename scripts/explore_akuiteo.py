"""Exploration des affaires Akuiteo pour compléter le mapping.

Lit les affaires avec le jeton configuré dans .env, puis produit dans le dossier exploration/ :
  - affaires_brutes.json        : la réponse Akuiteo telle quelle (avec toutes les options de lecture)
  - champs_remplis.csv          : chaque champ (chemin complet), son taux de remplissage et un exemple
  - codes_etat.csv              : les codes d’état d’affaire rencontrés (pour la table job_status)
  - apercu_sortie_smi.json      : le résultat du mapping actuel sur ces affaires

Usage :  python -m scripts.explore_akuiteo --limit 200
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app.akuiteo import AkuiteoClient
from app.config import get_settings
from app.mapping import load_mapping

ALL_READ_OPTIONS = [
    "CUSTOMER", "END_CUSTOMER", "PROJECT_CATEGORY", "PROJECT_SUB_CATEGORY", "PROJECT_SUB_CATEGORY_LEVEL2",
    "MANAGER", "PROD_MANAGER", "FINANCIAL_MANAGER", "SALES_MANAGER", "CHANGE_TRACKING", "COMPANY", "DIVISION",
    "ENTITY", "ACTIVITY", "DEPARTMENT", "PROJECT_STATE", "PROJECT_GROUP", "PREVIOUS_PROJECT", "NEXT_PROJECT",
    "YEAR", "CUSTOM_DATA", "ADDRESS", "OPPORTUNITY", "CAMPAIGN", "CONDITION_OF_PAYMENT",
]


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else k))
    elif isinstance(obj, list):
        out[prefix] = obj if obj and not isinstance(obj[0], (dict, list)) else (f"[{len(obj)} éléments]" if obj else [])
        if obj and isinstance(obj[0], dict):
            out.update(flatten(obj[0], f"{prefix}.0"))
    else:
        out[prefix] = obj
    return out


async def main(limit: int, out_dir: Path) -> None:
    s = get_settings()
    client = AkuiteoClient(
        base_url=s.akuiteo_base_url, api_token=s.akuiteo_api_token.get_secret_value(),
        company_code=s.akuiteo_company_code, read_options=ALL_READ_OPTIONS,
        page_size=min(limit, s.akuiteo_page_size), timeout=s.akuiteo_timeout_seconds,
    )
    try:
        me = await client.whoami()
        print(f"Connecté à Akuiteo en tant que : {(me.get('user') or me).get('code')}")
        projects = await client.search_projects(max_items=limit)
    finally:
        await client.aclose()

    out_dir.mkdir(exist_ok=True)
    (out_dir / "affaires_brutes.json").write_text(json.dumps(projects, ensure_ascii=False, indent=2), encoding="utf-8")

    filled: Counter[str] = Counter()
    example: dict[str, Any] = {}
    for p in projects:
        for k, v in flatten(p).items():
            if v not in (None, "", [], {}):
                filled[k] += 1
                example.setdefault(k, v)
    keys = sorted(set(filled) | {k for p in projects for k in flatten(p)})
    with open(out_dir / "champs_remplis.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Champ", "Remplissage", "% rempli", "Exemple"])
        for k in keys:
            n = filled.get(k, 0)
            w.writerow([k, f"{n}/{len(projects)}", round(100 * n / max(len(projects), 1)), str(example.get(k, ""))[:120]])

    states: dict[tuple, int] = defaultdict(int)
    for p in projects:
        st = p.get("projectState") or {}
        states[(st.get("code"), st.get("name"))] += 1
    with open(out_dir / "codes_etat.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Code état Akuiteo", "Libellé", "Nombre d’affaires"])
        for (code, name), n in sorted(states.items(), key=lambda x: -x[1]):
            w.writerow([code, name, n])

    mapping = load_mapping(s.mapping_file)
    preview = mapping.map_many(projects[:20])
    (out_dir / "apercu_sortie_smi.json").write_text(json.dumps({"value": preview}, ensure_ascii=False, indent=2), encoding="utf-8")

    custom = sorted(k for k in keys if k.startswith("customData."))
    print(f"{len(projects)} affaires lues, {len(keys)} champs distincts, {len(custom)} données personnalisées.")
    print("Données personnalisées trouvées :", ", ".join(custom) or "aucune")
    print(f"Résultats dans {out_dir.resolve()}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=200, help="nombre maximal d’affaires à analyser")
    ap.add_argument("--out", type=Path, default=Path("exploration"))
    args = ap.parse_args()
    asyncio.run(main(args.limit, args.out))
