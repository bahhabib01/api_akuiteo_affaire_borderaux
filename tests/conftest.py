"""Faux serveur Akuiteo (httpx.MockTransport) reproduisant le comportement observé sur fondasol-test."""
import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

TOKEN = "akt_api_TEST"
ROOT = os.path.dirname(os.path.dirname(__file__))


def make_quotation(number="SO.FONDA2600001", project="AVV.13T.01", state="VALIDATED", with_objects=True,
                   company="FONDA"):
    """Devis calqué sur la réponse réelle de fondasol (30/11/2026)."""
    gt = {"id": "1", "reference": "GT0001", "grouping": "GT", "name": "Gestion de Projet"}
    pelle = {"id": "6", "reference": "IN0016", "grouping": "IN", "name": "Reconnaissance à la pelle mécanique"}
    phase = {"id": "500000010", "code": "GT", "name": "Géotechnique", "projectId": project}
    lines = [
        {"id": "500000011", "projectId": project, "phaseId": None, "phase": None, "managementObjectId": number,
         "name": "Reconnaissance à la pelle mécanique", "quantity": 1.0, "unitPrice": 500.0, "amountTotal": 500.0,
         "rankNumber": 2.0, "itemId": "6", "item": pelle if with_objects else None, "billingMode": "FIXED_PRICE"},
        {"id": "500000010", "projectId": project, "phaseId": "500000010", "phase": phase if with_objects else None,
         "managementObjectId": number, "name": "Gestion de projet", "quantity": 1.0, "unitPrice": 1000.0,
         "amountTotal": 1000.0, "rankNumber": 1.0, "itemId": "1", "item": gt if with_objects else None,
         "billingMode": "FIXED_PRICE"},
    ]
    return {"id": number, "number": number, "projectId": project, "type": "QUOTATION", "state": state,
            "companyCode": company,
            "changeTracking": {"modificationTime": "2026-11-20T10:23:27.307+00:00"}, "lines": lines}


def make_project(i: int, **over):
    p = {
        "id": f"13T.26.{i:03d}",
        "code": f"13T.26.{i:03d}",
        "name": f"Construction d'une maison {i}",
        "companyCode": "FONDA",
        "customer": {"id": "500000012", "code": "C01116039", "name": "ARTELIA B.M.I."},
        "customerId": "500000012",
        "endCustomer": None,
        "internal": False,
        "projectState": {"id": "500000011", "code": "CLOSED", "name": "Clôturée"},
        "manager": {"id": "1", "code": "FOUAD.SAIDI", "name": "SAIDI", "firstName": "Fouad"},
        "salesManager": None,
        "entity": {"id": "500000012", "code": "31GT", "name": "Toulouse"},
        "department": {"id": "500000011", "code": "GEO", "name": "Géotechnique"},
        "previousProject": None,
        "budget": 3700.0,
        "customData": {"MISSION_TYPE": ["G2AVP", "G2PRO"], "STUDY_TYPE": {"value": "DIV"}},
        "productionEnd": {"initialDate": None, "expectedDate": "2099-12-30T23:00:00.000+00:00", "actualDate": "2025-05-14T22:00:00.000+00:00"},
        "address": {"line1": "25 Route de Toulouse", "line2": None, "postalCode": "81100", "city": "Castres", "country": "fr"},
        "changeTracking": {"createdTime": "2025-04-03T08:39:03.627+00:00"},
    }
    p.update(over)
    return p


class FakeAkuiteo:
    def __init__(self, n_projects: int = 3):
        self.projects = [make_project(i) for i in range(1, n_projects + 1)]
        self.projects.append(make_project(99, id="AVV.13T.01", code="AVV.13T.01"))  # affaire avec devis
        self.quotations = [make_quotation()]
        self.search_loads_objects = True  # False : la recherche ne charge pas item / phase (relecture par /read)
        self.customers = {"500000012": {"id": "500000012", "code": "C01116039", "name": "ARTELIA B.M.I."}}
        self.calls: list[httpx.Request] = []
        self.forbidden_companies: set[str] = set()
        self.fail_with: int | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.fail_with:
            return httpx.Response(self.fail_with, json={"status": 0, "message": f"Erreur simulée {self.fail_with}"})
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"status": 401, "message": "Unknown API Key"})
        path = request.url.path
        company = request.headers.get("X-Company-code")
        if path.endswith("/sales/quotations/search") and request.method == "POST":
            body = json.loads(request.content or b"{}")
            pid = body["lineCriteria"]["projectCriteria"]["id"]["value"]
            found = [q for q in self.quotations if q.get("companyCode", "FONDA") == company
                     and any(l["projectId"] == pid for l in q["lines"])]
            if not self.search_loads_objects:
                found = [{**q, "lines": [{**l, "item": None, "phase": None} for l in q["lines"]]} for q in found]
            off = int(request.url.params.get("offset", 0)); lim = int(request.url.params.get("limit", 500))
            return httpx.Response(200, json=found[off:off + lim])
        if "/sales/quotations/" in path and path.endswith("/read") and request.method == "POST":
            from urllib.parse import unquote
            qid = unquote(path.split("/sales/quotations/")[1].rsplit("/read", 1)[0])
            found = [q for q in self.quotations if q["id"] == qid]
            return httpx.Response(200, json=found[0]) if found else httpx.Response(404, json={})
        if "/crm/customers/" in path and request.method == "GET":
            cid = path.rsplit("/", 1)[1]
            cust = self.customers.get(cid)
            if cust is None:
                return httpx.Response(404, json={"name": "ApiNotFoundException"})
            return httpx.Response(200, json=cust)
        if path.endswith("/security/users/me"):
            return httpx.Response(200, json={"user": {"id": "500000041", "code": "API_DATA_MANAGER"}})
        if path.endswith("/read") and "/projectmanagement/projects/" in path and request.method == "POST":
            from urllib.parse import unquote
            pid = unquote(path.split("/projectmanagement/projects/")[1].rsplit("/read", 1)[0])
            body = json.loads(request.content or b"{}")
            if "FORM_CONFIG" in body.get("options", []):
                return httpx.Response(400, json={"message": "readOption FORM_CONFIG interdite"})
            if company in self.forbidden_companies:
                return httpx.Response(403, json={"message": "Société non autorisée"})
            # Comme Akuiteo : X-Company-code restreint la lecture aux affaires de cette société.
            found = [p for p in self.projects if p["id"] == pid and p.get("companyCode", "FONDA") == company]
            if not found:
                return httpx.Response(404, json={"name": "ApiNotFoundException",
                                                 "message": "La ressource ayant pour PathParam: project_id n'existe pas"})
            return httpx.Response(200, json=found[0])
        if path.endswith("/projectmanagement/projects/search") and request.method == "POST":
            body = json.loads(request.content or b"{}")
            clauses = {k: v for k, v in body.items() if k != "readOption"}
            if not clauses:
                return httpx.Response(400, json={"message": "Vous devez spécifier au moins une clause à l'intérieur des critères."})
            if "FORM_CONFIG" in (body.get("readOption") or {}).get("options", []):
                return httpx.Response(400, json={"message": "La readOption FORM_CONFIG n'est pas permise dans une recherche."})
            if request.headers.get("X-Company-code") != "FONDA":
                return httpx.Response(200, json=[])
            rows = self.projects
            idc = clauses.get("id", {})
            if idc.get("operator") == "IS":
                rows = [p for p in rows if p["id"] == idc.get("value")]
            limit = int(request.url.params.get("limit", 20))
            offset = int(request.url.params.get("offset", 0))
            return httpx.Response(200, json=rows[offset: offset + limit])
        return httpx.Response(404, json={"message": "not found"})


@pytest.fixture
def fake():
    return FakeAkuiteo()


@pytest.fixture
def settings(monkeypatch):
    from app.config import Settings

    return Settings(
        akuiteo_base_url="https://fake-akuiteo.test/akuiteo/rest",
        akuiteo_api_token=TOKEN,
        akuiteo_company_codes="FONDA,SENEG,MAROC",
        api_societe="fondasol",
        api_docs=True,
        akuiteo_page_size=2,  # petite page pour tester la pagination
        akuiteo_max_retries=1,
        api_username="smi",
        api_password="secret",
        cache_ttl_seconds=300,
        mapping_file=os.path.join(ROOT, "mapping", "fds_projet_smi.yaml"),
        log_level="WARNING",
        _env_file=None,
    )


def _client(settings, fake):
    from app.main import create_app

    app = create_app(settings, transport=httpx.MockTransport(fake.handler))
    c = TestClient(app)
    c.auth = ("smi", "secret")
    return c


@pytest.fixture
def client(settings, fake):
    """Configuration par défaut : SMI interroge affaire par affaire (liste complète désactivée)."""
    with _client(settings, fake) as c:
        yield c


@pytest.fixture
def client_list(settings, fake):
    """Variante avec ALLOW_FULL_LIST=true."""
    settings.allow_full_list = True
    with _client(settings, fake) as c:
        yield c


PREFIX = "/api/API_Akuiteo_SMI/fondasol"
URL = PREFIX + "/ODataV4/Company('FONDASOL')/FDS_PROJET_SMI"
ONE = {"$filter": "No eq '13T.26.001'"}  # ce qu’envoie SMI après la saisie du numéro
