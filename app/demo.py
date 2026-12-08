"""Données fictives pour API_DEMO=true : recette du déploiement (proxy, NSSM, Rundeck) sans appeler Akuiteo."""
from __future__ import annotations

from typing import Any


def demo_project(number: str) -> dict[str, Any]:
    return {
        "id": number, "code": number, "name": "AFFAIRE DE DÉMONSTRATION", "companyCode": "DEMO",
        "customer": {"id": "0", "code": "C000000000", "name": "CLIENT DÉMO"},
        "internal": False, "projectState": {"code": "OPEN"},
        "address": {"line1": "1 rue de la Démo", "postalCode": "75001", "city": "Paris", "country": "FR"},
        "projectStart": "2026-01-01T00:00:00.000+00:00",
    }


def demo_quotations(number: str) -> list[dict[str, Any]]:
    return [{
        "id": "SO.DEMO0001", "number": "SO.DEMO0001", "projectId": number, "state": "SIGNED",
        "changeTracking": {"modificationTime": "2026-01-01T00:00:00.000+00:00"},
        "lines": [{
            "id": "1", "projectId": number, "name": "Ligne de démonstration", "quantity": 1.0,
            "unitPrice": 100.0, "amountTotal": 100.0, "rankNumber": 1.0, "itemId": "1",
            "item": {"reference": "DEMO0001", "grouping": "GT"}, "billingMode": "FIXED_PRICE",
        }],
    }]
