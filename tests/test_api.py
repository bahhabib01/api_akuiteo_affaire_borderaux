import asyncio
import json


from .conftest import ONE, PREFIX, URL, make_project, make_quotation

# Clés et types de l’exemple NAV fourni par SMI (ordre inclus).
NAV_SAMPLE = json.loads(r"""{
 "No": "PR.31GT.25.0054", "Bill_to_Customer_No": "C01116039", "Search_Description": "INSTALLATION D'UNE ACTIVITÉ DE RECHARGE DE VL",
 "Description": "Installation d'une activité de recharge de VL", "Job_Status": "Closed", "Bill_to_Name": "ARTELIA B.M.I.",
 "Creation_Date": "2025-04-03", "Closing_Date": "2025-05-15", "Person_Responsible": "", "Job_Posting_Group": "AFFAIRE",
 "Project_Manager": "FONDAW2K\\FOUAD.SAIDI", "Sell_to_Customer_No": "C01116039", "Sell_to_Name": "ARTELIA B.M.I.",
 "Prescriber_Customer_No": "C01116039", "Prescriber_Name": "ARTELIA B.M.I.", "MyGeo_Order_No": "", "Internal_Job": false,
 "Bound_to_Job_No": "", "Delivery_Address": "25 Route de Toulouse", "Delivery_Address_2": "", "Delivery_Post_Code": "81100",
 "Delivery_City": "Castres", "Delivery_Country_Region_Code": "FR", "Delivery_GPS_Latitude": 43.5929123378298,
 "Delivery_GPS_Longitude": 2.21585334655762, "Data_migration_job": false, "Global_Dimension_1_Code": "31GT", "Study_Type": "DIV",
 "Mission_Type": "G2AVP|G2PRO", "Blocked": " ", "Geoloc_export_Error": "", "Geoloc_Do_not_export": false,
 "Sales_Type": "Sales with detailed slip", "SOLSCORE_Presentation_to_Cust": "Include in Engineering and presented to Cust.",
 "Total_WIP_Sales_Amount": 0, "Schedule_Total_Cost": 1713.5, "Usage_Total_Cost": 814, "Contract_Total_Price": 3700,
 "Contract_Invoiced_Price": 3700}""")


def _kind(v):
    return "number" if isinstance(v, (int, float)) and not isinstance(v, bool) else type(v).__name__


def test_auth_required(client):
    r = client.get(URL, params=ONE, auth=None)
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    assert client.get(URL, params=ONE, auth=("smi", "mauvais")).status_code == 401


def test_health_is_public(client):
    assert client.get("/healthz", auth=None).json() == {"status": "OK", "societe": "fondasol"}


def test_format_identique_nav(client, fake):
    r = client.get(URL, params=ONE)
    assert r.status_code == 200
    assert r.headers["odata-version"] == "4.0"
    body = r.json()
    assert body["@odata.context"].endswith("/ODataV4/$metadata#Company('FONDASOL')/FDS_PROJET_SMI")
    assert list(body) == ["@odata.context", "value"]
    assert len(body["value"]) == 1
    row = body["value"][0]
    assert list(row) == list(NAV_SAMPLE), "les champs et leur ordre doivent être ceux de NAV"
    for k, v in NAV_SAMPLE.items():
        assert _kind(row[k]) == _kind(v), f"type différent pour {k}: {row[k]!r}"


def test_valeurs_mappees(client):
    row = client.get(URL, params=ONE).json()["value"][0]
    assert row["No"] == "13T.26.001"
    assert row["Bill_to_Customer_No"] == "C01116039"
    assert row["Search_Description"] == "CONSTRUCTION D'UNE MAISON 1"
    assert row["Job_Status"] == "Closed"
    assert row["Creation_Date"] == "2025-04-03"
    assert row["Closing_Date"] == "2025-05-15"  # 2025-05-14T22:00Z = 15 mai à Paris
    assert row["Project_Manager"] == "FONDAW2K\\FOUAD.SAIDI"
    assert row["Sell_to_Customer_No"] == "C01116039"  # pas de client final : repli sur le client facturé
    assert row["Delivery_Address_2"] == ""
    assert row["Delivery_Country_Region_Code"] == "FR"
    assert row["Global_Dimension_1_Code"] == "31GT"
    assert row["Mission_Type"] == "G2AVP|G2PRO"
    assert row["Study_Type"] == "DIV"  # donnée personnalisée {"value": ...}
    assert row["Blocked"] == " "
    assert row["Contract_Total_Price"] == 3700
    assert row["Delivery_GPS_Latitude"] == 0


def test_adresse_vide_dans_akuiteo(client, fake):
    """Cas réel de 13T.26.002 : l’objet address existe mais tous ses champs sont null."""
    fake.projects[0]["address"] = {"id": "500010191", "line1": None, "postalCode": None, "city": None, "country": None, "countryName": ""}
    row = client.get(URL, params=ONE).json()["value"][0]
    assert row["Delivery_Address"] == "" and row["Delivery_City"] == "" and row["Delivery_Country_Region_Code"] == "FR"


def test_numero_avec_caracteres_speciaux(client, fake):
    fake.projects.append(make_project(9, id="AB/12 X", code="AB/12 X"))
    r = client.get(URL, params={"$filter": "No eq 'AB/12 X'"})
    assert [x["No"] for x in r.json()["value"]] == ["AB/12 X"]
    assert "/projects/AB%2F12%20X/read" in str(fake.calls[-1].url)


def test_adresse_reelle_13T_26_002(client, fake):
    """Adresse saisie dans Akuiteo le 30/11 sur 13T.26.002 (réponse /read réelle)."""
    fake.projects[0]["address"] = {
        "id": "500010191", "line1": "Test remonté adresse via API", "line2": None, "line3": None,
        "cedex": None, "postalCode": "13001", "city": "Marseille ", "country": None,
        "countryName": "", "phone": "0652535455"}
    row = client.get(URL, params=ONE).json()["value"][0]
    assert row["Delivery_Address"] == "Test remonté adresse via API"
    assert row["Delivery_Address_2"] == ""
    assert row["Delivery_Post_Code"] == "13001"
    assert row["Delivery_City"] == "Marseille"
    assert row["Delivery_Country_Region_Code"] == "FR"


def test_client_complete_via_crm(client, fake):
    """Cas réel : /read renvoie customer=null mais customerId / endCustomerId remplis."""
    fake.projects[0].update(customer=None, endCustomer=None, endCustomerId="500000012")
    row = client.get(URL, params=ONE).json()["value"][0]
    assert row["Bill_to_Customer_No"] == "C01116039"
    assert row["Sell_to_Name"] == "ARTELIA B.M.I."
    crm = [c for c in fake.calls if "/crm/customers/" in c.url.path]
    assert len(crm) == 1, "client = client final : un seul appel CRM"


def test_client_deja_charge_pas_d_appel_crm(client, fake):
    client.get(URL, params=ONE)
    assert not [c for c in fake.calls if "/crm/customers/" in c.url.path]


def test_appel_akuiteo_correct(client, fake):
    client.get(URL, params=ONE)
    assert len(fake.calls) == 1, "une saisie = un seul appel Akuiteo, ciblé"
    req = fake.calls[0]
    assert req.headers["X-Company-code"] == "FONDA"
    assert req.url.path.endswith("/projectmanagement/projects/13T.26.001/read")
    body = json.loads(req.content)
    assert "ADDRESS" in body["options"] and "FORM_CONFIG" not in body["options"]


def test_cache(client, fake):
    client.get(URL, params=ONE)
    n = len(fake.calls)
    client.get(URL, params=ONE)
    assert len(fake.calls) == n, "une nouvelle saisie du même numéro est servie par le cache"
    client.post(PREFIX + "/cache/refresh")
    client.get(URL, params=ONE)
    assert len(fake.calls) > n


def test_saisie_numero_scenario_smi(client, fake):
    """Le scénario SMI : l’utilisateur saisit 13T.26.002, SMI appelle avec $filter, une seule affaire revient."""
    r = client.get(URL, params={"$filter": "No eq '13T.26.002'"})
    assert r.status_code == 200
    assert [x["No"] for x in r.json()["value"]] == ["13T.26.002"]
    assert fake.calls[-1].url.path.endswith("/projects/13T.26.002/read")
    body = json.loads(fake.calls[-1].content)
    assert "CUSTOMER" in body["options"], "toutes les infos de l’affaire sont demandées"


def test_numero_avec_espaces(client):
    r = client.get(URL, params={"$filter": "No eq ' 13T.26.002 '"})
    assert [x["No"] for x in r.json()["value"]] == ["13T.26.002"]


def test_numero_inconnu(client):
    r = client.get(URL, params={"$filter": "No eq 'INCONNU'"})
    assert r.status_code == 200 and r.json()["value"] == [], "comme NAV : tableau vide"


def test_acces_par_cle(client):
    r = client.get(URL + "('13T.26.002')")
    body = r.json()
    assert r.status_code == 200 and body["No"] == "13T.26.002" and "value" not in body
    assert body["@odata.context"].endswith("FDS_PROJET_SMI/$entity")
    assert client.get(URL + "(No='13T.26.002')").json()["No"] == "13T.26.002"
    assert client.get(URL + "('INCONNU')").status_code == 404
    assert client.get(URL + "(Autre='13T.26.002')").status_code == 400
    assert set(client.get(URL + "('13T.26.002')", params={"$select": "No,Job_Status"}).json()) == {"@odata.context", "No", "Job_Status"}


def test_liste_complete_desactivee_par_defaut(client, fake):
    r = client.get(URL)
    assert r.status_code == 400 and "numéro d’affaire" in r.json()["error"]["message"]
    assert fake.calls == [], "aucun appel Akuiteo sans numéro"


def test_liste_complete_si_autorisee(client_list):
    body = client_list.get(URL).json()
    assert len(body["value"]) == 4  # 4 affaires lues sur 2 pages (page_size=2)


def test_options_odata(client_list):
    client = client_list
    r = client.get(URL, params={"$filter": "Job_Status eq 'Closed' and startswith(No,'13T')", "$select": "No,Description",
                                "$orderby": "No desc", "$top": "2", "$skip": "0", "$count": "true"})
    body = r.json()
    assert body["@odata.count"] == 3
    assert [x["No"] for x in body["value"]] == ["13T.26.003", "13T.26.002"]
    assert set(body["value"][0]) == {"No", "Description"}


def test_erreurs_odata(client):
    for params in ({"$filter": "Inconnu eq 'x'"}, {"$select": "Pas_un_champ"}, {"$top": "-1"}, {"$filter": "No eq"}):
        r = client.get(URL, params=params)
        assert r.status_code == 400 and r.json()["error"]["code"] == "BadRequest", params


def test_societe_inconnue(client):
    assert client.get(PREFIX + "/ODataV4/Company('AUTRE')/FDS_PROJET_SMI").status_code == 404
    assert client.get(PREFIX + "/ODataV4/Company('FONDASOL')/AUTRE").status_code == 404


def test_url_encodee(client):
    assert client.get(PREFIX + "/ODataV4/Company(%27FONDASOL%27)/FDS_PROJET_SMI", params=ONE).status_code == 200
    assert client.get(PREFIX + "/ODataV4/Company(%27FONDASOL%27)/FDS_PROJET_SMI(%2713T.26.002%27)").status_code == 200


def test_erreur_akuiteo_renvoyee_en_502(client, fake):
    fake.fail_with = 500
    r = client.get(URL, params=ONE)
    assert r.status_code == 502
    assert "Akuiteo 500" in r.json()["error"]["message"]


def test_jeton_invalide(settings, fake):
    import httpx
    from fastapi.testclient import TestClient

    from app.main import create_app

    settings.akuiteo_api_token = type(settings.akuiteo_api_token)("akt_api_FAUX")
    with TestClient(create_app(settings, transport=httpx.MockTransport(fake.handler))) as c:
        r = c.get(URL, params=ONE, auth=("smi", "secret"))
    assert r.status_code == 502 and "jeton API invalide" in r.json()["error"]["message"]


def test_health_akuiteo_et_mapping(client):
    assert client.get(PREFIX + "/health/akuiteo").json()["akuiteo_user"] == "API_DATA_MANAGER"
    m = client.get(PREFIX + "/mapping").json()
    assert len(m["FDS_PROJET_SMI"]["fields"]) == 39 and m["FDS_PROJET_SMI"]["key"] == "No"
    assert m["Bordereau_de_prix"]["key"] == "Job_No"


def test_robustesse_affaire_incomplete(client, fake):
    fake.projects = [{"id": "X.1"}]  # affaire presque vide : aucun plantage, valeurs par défaut NAV
    row = client.get(URL, params={"$filter": "No eq 'X.1'"}).json()["value"][0]
    assert row["No"] == "X.1" and row["Closing_Date"] == "0001-01-01" and row["Internal_Job"] is False
    assert row["Project_Manager"] == "" and row["Job_Status"] == "Open"


def test_chargement_concurrent_un_seul_appel(settings, fake):
    """Plusieurs requêtes simultanées ne déclenchent qu’un seul chargement Akuiteo."""
    from app.cache import TTLCache

    cache, loads = TTLCache(60), []

    async def loader():
        loads.append(1)
        await asyncio.sleep(0.05)
        return [1]

    async def run():
        await asyncio.gather(*[cache.get_or_load("k", loader) for _ in range(10)])

    asyncio.run(run())
    assert len(loads) == 1


# ---------------------------------------------------------------- bordereaux de prix
BURL = PREFIX + "/ODataV4/Company('FONDASOL')/Bordereau_de_prix"
BONE = {"$filter": "Job_No eq 'AVV.13T.01'"}
NAV_BORDEREAU_KEYS = ["@odata.etag", "Job_No", "Job_Task_No", "Line_Type", "Document_No", "Type", "No",
                      "Description_for_sales_quote", "Unit_of_Measure_Code", "Quantity", "Unit_Price", "Line_Amount"]


def test_bordereau_format_nav(client):
    r = client.get(BURL, params=BONE)
    assert r.status_code == 200
    body = r.json()
    assert body["@odata.context"].endswith("/ODataV4/$metadata#Company('FONDASOL')/Bordereau_de_prix")
    rows = body["value"]
    assert [list(x) for x in rows] == [NAV_BORDEREAU_KEYS] * 2, "mêmes champs, même ordre que NAV"
    first, second = rows
    assert first == {**first, "Job_No": "AVV.13T.01", "Job_Task_No": "GT", "Line_Type": "Billable",
                     "Document_No": "SO.FONDA2600001", "Type": "Item", "No": "GT0001",
                     "Description_for_sales_quote": "Gestion de projet", "Unit_of_Measure_Code": "FT",
                     "Quantity": 1, "Unit_Price": 1000, "Line_Amount": 1000}
    assert first["@odata.etag"].startswith('W/"')
    assert second["No"] == "IN0016" and second["Job_Task_No"] == "IN", "sans phase : regroupement de l’article"
    assert isinstance(first["Quantity"], int), "1.0 rendu 1 comme NAV"


def test_bordereau_filtre_complementaire(client):
    r = client.get(BURL, params={"$filter": "Job_No eq 'AVV.13T.01' and Job_Task_No eq 'IN'"})
    assert [x["No"] for x in r.json()["value"]] == ["IN0016"]


def test_bordereau_etats_de_devis(client, fake):
    fake.quotations.append(make_quotation("SO.FONDA2600099", state="DRAFT"))
    fake.quotations.append(make_quotation("SO.FONDA2600002", state="SIGNED"))
    docs = {x["Document_No"] for x in client.get(BURL, params=BONE).json()["value"]}
    assert docs == {"SO.FONDA2600001", "SO.FONDA2600002"}, "brouillons exclus (QUOTATION_STATES)"


def test_bordereau_relecture_si_articles_absents(client, fake):
    fake.search_loads_objects = False
    rows = client.get(BURL, params=BONE).json()["value"]
    assert rows[0]["No"] == "GT0001" and rows[0]["Job_Task_No"] == "GT"
    assert any(c.url.path.endswith("/sales/quotations/SO.FONDA2600001/read") for c in fake.calls)


def test_bordereau_pas_de_relecture_si_complet(client, fake):
    client.get(BURL, params=BONE)
    assert not [c for c in fake.calls if "/sales/quotations/" in c.url.path and c.url.path.endswith("/read")]


def test_bordereau_affaire_sans_devis(client):
    r = client.get(BURL, params={"$filter": "Job_No eq '13T.26.002'"})
    assert r.status_code == 200 and r.json()["value"] == []


def test_bordereau_sans_numero_refuse(client):
    assert client.get(BURL).status_code == 400
    assert client.get(BURL + "('AVV.13T.01')").status_code == 400


def test_bordereau_auth_obligatoire(client):
    assert client.get(BURL, params=BONE, auth=("x", "y")).status_code == 401


def test_docs_affiche_les_options_odata(client):
    """Les champs $filter, $select… doivent apparaître dans /docs (schéma OpenAPI)."""
    spec = client.get(PREFIX + "/openapi.json").json()
    op = spec["paths"][PREFIX + "/ODataV4/Company('{company}')/{resource}"]["get"]
    names = {p["name"] for p in op["parameters"]}
    assert {"company", "resource", "$filter", "$select", "$orderby", "$top", "$skip", "$count"} <= names


def test_bordereau_depuis_docs_champ_filter(client):
    """Ce que /docs envoie : resource=Bordereau_de_prix, $filter en paramètre de requête."""
    r = client.get(BURL, params={"$filter": "Job_No eq 'AVV.13T.01'", "$select": "No,Line_Amount", "$count": "true"})
    body = r.json()
    assert r.status_code == 200 and body["@odata.count"] == 2
    assert body["value"] == [{"No": "GT0001", "Line_Amount": 1000}, {"No": "IN0016", "Line_Amount": 500}]


def test_bordereau_filtre_colle_dans_resource(client):
    """Erreur de saisie réelle dans /docs : tout le filtre dans le champ resource (avec un " en trop)."""
    from urllib.parse import quote
    res = quote("Bordereau_de_prix?$filter=Job_No eq 'AVV.13T.01'\"", safe="")
    r = client.get(f"{PREFIX}/ODataV4/Company('FONDASOL')/{res}")
    assert r.status_code == 200 and len(r.json()["value"]) == 2


def test_top_invalide_reste_400(client):
    assert client.get(URL, params={**ONE, "$top": "abc"}).status_code == 400


# ---------------------------------------------------------------- affaire + bordereau en un seul appel
def _affaire_avv(fake):
    fake.projects.append(make_project(9, id="AVV.13T.01", code="AVV.13T.01"))


def test_expand_par_cle(client, fake):
    _affaire_avv(fake)
    r = client.get(URL + "('AVV.13T.01')", params={"$expand": "Bordereau_de_prix"})
    assert r.status_code == 200
    body = r.json()
    assert body["No"] == "AVV.13T.01" and "Bill_to_Customer_No" in body
    keys = list(body)
    assert keys[-1] == "Bordereau_de_prix", "les 39 champs NAV d’abord, puis le bordereau"
    assert [x["No"] for x in body["Bordereau_de_prix"]] == ["GT0001", "IN0016"]
    assert list(body["Bordereau_de_prix"][0]) == NAV_BORDEREAU_KEYS


def test_expand_par_filtre(client, fake):
    _affaire_avv(fake)
    r = client.get(URL, params={"$filter": "No eq 'AVV.13T.01'", "$expand": "Bordereau_de_prix"})
    row = r.json()["value"][0]
    assert row["No"] == "AVV.13T.01" and len(row["Bordereau_de_prix"]) == 2


def test_expand_affaire_sans_devis(client):
    row = client.get(URL, params={**ONE, "$expand": "Bordereau_de_prix"}).json()["value"][0]
    assert row["No"] == "13T.26.001" and row["Bordereau_de_prix"] == []


def test_expand_avec_select(client, fake):
    _affaire_avv(fake)
    body = client.get(URL + "('AVV.13T.01')", params={"$expand": "Bordereau_de_prix", "$select": "No"}).json()
    assert set(body) == {"@odata.context", "No", "Bordereau_de_prix"}


def test_sans_expand_inchange(client, fake):
    _affaire_avv(fake)
    body = client.get(URL + "('AVV.13T.01')").json()
    assert "Bordereau_de_prix" not in body
    assert not [c for c in fake.calls if "/sales/" in c.url.path], "pas d’appel devis si non demandé"


def test_expand_inconnu(client):
    assert client.get(URL, params={**ONE, "$expand": "Truc"}).status_code == 400


def test_expand_affaire_inconnue(client):
    r = client.get(URL + "('ZZZ')", params={"$expand": "Bordereau_de_prix"})
    assert r.status_code == 404
