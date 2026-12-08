"""Contrat du guide : /api/API_Akuiteo_SMI/<societe>/affaire|bordereaux_prix/<numéro>,
recherche multi-sociétés Akuiteo (FONDA puis SENEG…), Argon2, API_CONFIG_FILE, mode démo, healthz."""
import os

import httpx
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from .conftest import PREFIX, ROOT, TOKEN, make_project, make_quotation
from .test_api import NAV_BORDEREAU_KEYS, NAV_SAMPLE

AFF = PREFIX + "/affaire/"
BDX = PREFIX + "/bordereaux_prix/"


# ---------------------------------------------------------------- URL simples, numéro en clair
def test_affaire_url_simple(client):
    """Même forme que la sortie NAV attendue par SMI : {"@odata.context", "value": [affaire]}."""
    r = client.get(AFF + "13T.26.001")
    assert r.status_code == 200
    body = r.json()
    assert list(body) == ["@odata.context", "value"], "structure NAV : contexte puis value"
    assert len(body["value"]) == 1
    row = body["value"][0]
    assert row["No"] == "13T.26.001"
    assert list(row) == list(NAV_SAMPLE), "39 champs NAV, même ordre"
    for k, v in NAV_SAMPLE.items():
        assert type(row[k]) is type(v) or (isinstance(v, (int, float)) and isinstance(row[k], (int, float))), k
    assert body["@odata.context"].endswith("/ODataV4/$metadata#Company('FONDASOL')/FDS_PROJET_SMI"), "comme NAV"
    assert r.headers["X-Akuiteo-Company"] == "FONDA"


def test_bordereaux_url_simple(client):
    r = client.get(BDX + "AVV.13T.01")
    assert r.status_code == 200
    rows = r.json()["value"]
    assert [x["No"] for x in rows] == ["GT0001", "IN0016"]
    assert list(rows[0]) == NAV_BORDEREAU_KEYS


def test_affaire_inconnue_value_vide(client):
    """Comme NAV avec $filter : affaire introuvable -> 200 et "value": []."""
    for url in (AFF + "ZZZ.00.000", BDX + "ZZZ.00.000"):
        r = client.get(url)
        assert r.status_code == 200 and r.json()["value"] == []
        assert "X-Akuiteo-Company" not in r.headers
        assert "Company('FONDASOL')" in r.json()["@odata.context"], "contexte NAV par défaut si introuvable"


def test_affaire_sans_devis_bordereau_vide(client):
    r = client.get(BDX + "13T.26.002")
    assert r.status_code == 200 and r.json()["value"] == []


def test_numero_avec_espaces_ou_quotes(client):
    assert client.get(AFF + " 13T.26.001 ").json()["value"][0]["No"] == "13T.26.001"
    assert client.get(AFF + "'13T.26.001'").json()["value"][0]["No"] == "13T.26.001"


def test_numero_avec_slash(client, fake):
    fake.projects.append(make_project(50, id="AB/12", code="AB/12"))
    r = client.get(AFF + "AB/12")
    assert r.status_code == 200 and r.json()["value"][0]["No"] == "AB/12"
    assert "/projects/AB%2F12/read" in str(fake.calls[-1].url)


def test_auth_obligatoire_sur_les_routes(client):
    for url in (AFF + "13T.26.001", BDX + "AVV.13T.01"):
        r = client.get(url, auth=None)
        assert r.status_code == 401 and r.headers["WWW-Authenticate"] == "Basic"
        assert client.get(url, auth=("smi", "faux")).status_code == 401


def test_autre_societe_dans_url_404(client):
    """L’instance fondasol ne répond pas aux URL des autres sociétés (routées vers leur propre service)."""
    assert client.get("/api/API_Akuiteo_SMI/enviroc/affaire/13T.26.001").status_code == 404
    assert client.get("/api/API_Akuiteo_SMI/affaire/13T.26.001").status_code == 404


# ---------------------------------------------------------------- recherche multi-sociétés
def test_cherche_dabord_dans_fonda(client, fake):
    client.get(AFF + "13T.26.001")
    reads = [c.headers["X-Company-code"] for c in fake.calls if c.url.path.endswith("/read")]
    assert reads == ["FONDA"], "trouvée dans FONDA : SENEG n’est pas interrogée"


def test_trouve_dans_seneg(client, fake):
    fake.projects.append(make_project(60, id="SN.26.001", code="SN.26.001", companyCode="SENEG"))
    r = client.get(AFF + "SN.26.001")
    assert r.status_code == 200 and r.headers["X-Akuiteo-Company"] == "SENEG"
    assert "Company('FONDASOL')" in r.json()["@odata.context"], "contexte identique à NAV"
    reads = [c.headers["X-Company-code"] for c in fake.calls if "/projectmanagement/" in c.url.path]
    assert reads == ["FONDA", "SENEG"], "ordre : FONDA puis SENEG"


def test_ordre_puis_les_autres(client, fake):
    fake.projects.append(make_project(61, id="MA.26.001", code="MA.26.001", companyCode="MAROC"))
    r = client.get(AFF + "MA.26.001")
    assert r.headers["X-Akuiteo-Company"] == "MAROC"
    reads = [c.headers["X-Company-code"] for c in fake.calls if "/projectmanagement/" in c.url.path]
    assert reads == ["FONDA", "SENEG", "MAROC"]


def test_bordereau_lu_dans_la_societe_de_laffaire(client, fake):
    fake.projects.append(make_project(62, id="SN.26.002", code="SN.26.002", companyCode="SENEG"))
    fake.quotations.append(make_quotation("SO.SENEG0001", project="SN.26.002", state="SIGNED", company="SENEG"))
    r = client.get(BDX + "SN.26.002")
    assert "Company('FONDASOL')/Bordereau_de_prix" in r.json()["@odata.context"]
    assert r.headers["X-Akuiteo-Company"] == "SENEG"
    assert [x["Document_No"] for x in r.json()["value"]] == ["SO.SENEG0001", "SO.SENEG0001"]
    quote_calls = [c for c in fake.calls if "/sales/" in c.url.path]
    assert quote_calls and all(c.headers["X-Company-code"] == "SENEG" for c in quote_calls)


def test_client_crm_lu_dans_la_societe_de_laffaire(client, fake):
    fake.projects.append(make_project(63, id="SN.26.003", code="SN.26.003", companyCode="SENEG",
                                      customer=None, customerId="500000012"))
    client.get(AFF + "SN.26.003")
    crm = [c for c in fake.calls if "/crm/customers/" in c.url.path]
    assert crm and crm[0].headers["X-Company-code"] == "SENEG"


def test_societe_interdite_ignoree(client, fake):
    fake.forbidden_companies = {"FONDA"}
    fake.projects.append(make_project(64, id="SN.26.004", code="SN.26.004", companyCode="SENEG"))
    r = client.get(AFF + "SN.26.004")
    assert r.status_code == 200 and r.headers["X-Akuiteo-Company"] == "SENEG"


def test_affaire_dune_autre_societe_ignoree(settings, fake):
    """Si Akuiteo renvoyait une affaire d’une autre société malgré l’en-tête, elle ne doit pas être prise."""
    original = fake.handler

    def leaky(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/projectmanagement/projects/X.LEAK/read"):
            fake.calls.append(request)
            return httpx.Response(200, json=make_project(70, id="X.LEAK", companyCode="MAROC"))
        return original(request)

    from app.main import create_app
    with TestClient(create_app(settings, transport=httpx.MockTransport(leaky))) as c:
        r = c.get(AFF + "X.LEAK", auth=("smi", "secret"))
    assert r.status_code == 200 and r.headers["X-Akuiteo-Company"] == "MAROC"
    codes = [x.headers["X-Company-code"] for x in fake.calls if x.url.path.endswith("X.LEAK/read")]
    assert codes == ["FONDA", "SENEG", "MAROC"], "FONDA et SENEG ignorées (companyCode MAROC)"


def test_une_seule_recherche_pour_affaire_puis_bordereau(client, fake):
    fake.projects.append(make_project(65, id="SN.26.005", code="SN.26.005", companyCode="SENEG"))
    client.get(AFF + "SN.26.005")
    client.get(BDX + "SN.26.005")
    reads = [c for c in fake.calls if "/projectmanagement/" in c.url.path]
    assert len(reads) == 2, "la société trouvée est mise en cache (FONDA puis SENEG, une seule fois)"


# ---------------------------------------------------------------- sécurité et configuration
def _make(settings, fake, **over):
    from app.main import create_app
    for k, v in over.items():
        setattr(settings, k, v)
    return TestClient(create_app(settings, transport=httpx.MockTransport(fake.handler)))


def test_argon2(settings, fake):
    from pydantic import SecretStr
    h = PasswordHasher().hash("Tr3s-Secret!")
    with _make(settings, fake, api_password_hash=SecretStr(h), api_password=None) as c:
        assert c.get(AFF + "13T.26.001", auth=("smi", "Tr3s-Secret!")).status_code == 200
        assert c.get(AFF + "13T.26.001", auth=("smi", "secret")).status_code == 401
        assert c.get(AFF + "13T.26.001", auth=("autre", "Tr3s-Secret!")).status_code == 401


def test_docs_desactivees_par_defaut(settings, fake):
    with _make(settings, fake, api_docs=False) as c:
        assert c.get(PREFIX + "/docs").status_code == 404
        assert c.get(PREFIX + "/openapi.json").status_code == 404
        assert c.get("/docs").status_code == 404


def test_docs_sous_le_prefixe(client):
    assert client.get(PREFIX + "/docs", auth=None).status_code == 200
    paths = client.get(PREFIX + "/openapi.json").json()["paths"]
    assert PREFIX + "/affaire/{nom_affaire}" in paths and PREFIX + "/bordereaux_prix/{nom_affaire}" in paths


def test_mode_demo_sans_akuiteo(settings, fake):
    with _make(settings, fake, api_demo=True) as c:
        c.auth = ("smi", "secret")
        a = c.get(AFF + "AFF001")
        b = c.get(BDX + "AFF001")
    assert a.status_code == 200 and a.json()["value"][0]["No"] == "AFF001" and a.headers["X-Akuiteo-Company"] == "DEMO"
    assert b.json()["value"][0]["Job_No"] == "AFF001"
    assert fake.calls == [], "aucun appel à Akuiteo en mode démo"


def test_healthz_pour_rundeck(client):
    assert client.get("/healthz", auth=None).json() == {"status": "OK", "societe": "fondasol"}


def _cfg(tmp_path, body):
    f = tmp_path / "x.env"
    f.write_text(body, encoding="utf-8")
    from app.config import Settings
    return lambda: Settings(_env_file=str(f))


def test_config_fichier_societe(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith(("API_", "AKUITEO_")):
            monkeypatch.delenv(k)
    h = PasswordHasher().hash("x")
    s = _cfg(tmp_path, f"API_SOCIETE=Senegal\nAPI_USERNAME=api_senegal\nAPI_PASSWORD_HASH='{h}'\n"
                       f"AKUITEO_API_TOKEN={TOKEN}\nAKUITEO_COMPANY_CODES=PRDTS, fonda ,PRDTS,*****\n")()
    assert s.api_societe == "senegal" and s.prefix == "/api/API_Akuiteo_SMI/senegal"
    assert s.company_codes == ["PRDTS", "FONDA"], "majuscules, sans doublon ni *****"
    assert s.api_docs is False and s.api_demo is False


def test_config_ancien_nom_company_code(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith(("API_", "AKUITEO_")):
            monkeypatch.delenv(k)
    s = _cfg(tmp_path, f"API_SOCIETE=fondasol\nAPI_USERNAME=u\nAPI_PASSWORD=p\nAKUITEO_API_TOKEN={TOKEN}\nAKUITEO_COMPANY_CODE=FONDA\n")()
    assert s.company_codes == ["FONDA"]


@pytest.mark.parametrize("body,msg", [
    ("API_SOCIETE=autre\nAPI_USERNAME=u\nAPI_PASSWORD=p\n", "API_SOCIETE"),
    ("API_SOCIETE=prodetis\nAPI_USERNAME=u\nAPI_PASSWORD=p\n", "API_SOCIETE"),  # remplacée par senegal
    ("API_SOCIETE=fondasol\nAPI_USERNAME=u\nAPI_PASSWORD=p\nAKUITEO_COMPANY_CODES=*****\n", "AKUITEO_COMPANY_CODES"),
    ("API_SOCIETE=fondasol\nAPI_USERNAME=u\n", "Identifiants manquants"),
    ("API_SOCIETE=fondasol\nAPI_USERNAME=u\nAPI_PASSWORD_HASH=pas-un-hash\n", "Argon2"),
    ("API_USERNAME=u\nAPI_PASSWORD=p\n", "api_societe"),
])
def test_config_invalide_refusee(tmp_path, monkeypatch, body, msg):
    for k in list(os.environ):
        if k.startswith(("API_", "AKUITEO_")):
            monkeypatch.delenv(k)
    with pytest.raises(Exception) as exc:
        _cfg(tmp_path, body + f"AKUITEO_API_TOKEN={TOKEN}\n")()
    assert msg in str(exc.value)


def test_point_entree_main_app(tmp_path, monkeypatch):
    """python -m uvicorn main:app, configuration lue via API_CONFIG_FILE (comme NSSM)."""
    import importlib
    import sys
    for k in list(os.environ):
        if k.startswith(("API_", "AKUITEO_")):
            monkeypatch.delenv(k)
    h = PasswordHasher().hash("x")
    f = tmp_path / "enviroc.env"
    f.write_text(f"API_SOCIETE=enviroc\nAPI_USERNAME=api_enviroc\nAPI_PASSWORD_HASH='{h}'\n"
                 f"AKUITEO_API_TOKEN={TOKEN}\nAKUITEO_COMPANY_CODES=RETFR\n", encoding="utf-8")
    monkeypatch.setenv("API_CONFIG_FILE", str(f))
    monkeypatch.chdir(ROOT)
    from app.config import get_settings
    get_settings.cache_clear()
    sys.modules.pop("main", None)
    try:
        main = importlib.import_module("main")
        with TestClient(main.app) as c:
            assert c.get("/healthz").json() == {"status": "OK", "societe": "enviroc"}
    finally:
        get_settings.cache_clear()
        sys.modules.pop("main", None)


def _clean_env(monkeypatch):
    for k in list(os.environ):
        if k.startswith(("API_", "AKUITEO_")):
            monkeypatch.delenv(k)


def test_fichier_de_config_introuvable_echec_immediat(tmp_path, monkeypatch):
    from app.config import get_settings
    _clean_env(monkeypatch)
    monkeypatch.setenv("API_CONFIG_FILE", str(tmp_path / "absent.env"))
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="introuvable"):
            get_settings()
    finally:
        get_settings.cache_clear()


def test_service_charge_uniquement_son_fichier(tmp_path, monkeypatch):
    """Comme dotenv_values() du guide : les variables de la machine ne remplacent pas le fichier."""
    from app.config import get_settings
    _clean_env(monkeypatch)
    h = PasswordHasher().hash("x")
    f = tmp_path / "fondasol.env"
    f.write_text(f"API_SOCIETE=fondasol\nAPI_USERNAME=api_fondasol\nAPI_PASSWORD_HASH='{h}'\n"
                 f"AKUITEO_API_TOKEN=akt_api_FICHIER\n", encoding="utf-8")
    monkeypatch.setenv("API_CONFIG_FILE", str(f))
    monkeypatch.setenv("API_SOCIETE", "senegal")
    monkeypatch.setenv("AKUITEO_API_TOKEN", "akt_api_MACHINE")
    get_settings.cache_clear()
    try:
        s = get_settings()
        assert s.api_societe == "fondasol"
        assert s.akuiteo_api_token.get_secret_value() == "akt_api_FICHIER"
    finally:
        get_settings.cache_clear()


def test_redoc_sous_le_prefixe(client):
    assert client.get(PREFIX + "/redoc", auth=None).status_code == 200
