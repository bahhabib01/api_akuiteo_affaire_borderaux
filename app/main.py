"""Service FastAPI : expose les affaires et bordereaux de prix Akuiteo au format NAV pour SMI.

Une instance par société (API_SOCIETE = fondasol, enviroc ou senegal), publiée sous
  https://n8n.fondasol.fr/api/API_Akuiteo_SMI/<societe>/   (cf. guide de déploiement)
  GET /api/API_Akuiteo_SMI/<societe>/affaire/<numéro>          -> l’affaire, format NAV FDS_PROJET_SMI
  GET /api/API_Akuiteo_SMI/<societe>/bordereaux_prix/<numéro>  -> les lignes du bordereau, format NAV
  GET /healthz                                                  -> santé locale (non publiée par le proxy)
L’affaire est cherchée dans les sociétés Akuiteo d’AKUITEO_COMPANY_CODES, dans l’ordre (FONDA, puis SENEG,
puis les autres). La société trouvée est renvoyée dans @odata.context (Company('FONDA')) et dans
l’en-tête X-Akuiteo-Company ; le bordereau et la fiche client sont lus dans cette société.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse

from .akuiteo import AkuiteoClient, AkuiteoError
from .bordereau import quotation_lines
from .cache import TTLCache
from .config import Settings, get_settings
from .demo import demo_project, demo_quotations
from .mapping import EntityMapping, load_mapping
from .odata import ODataQueryError, parse_query
from .security import require_basic_auth

log = logging.getLogger("service")
ODATA_MEDIA = "application/json; odata.metadata=minimal"
# FDS_PROJET_SMI, FDS_PROJET_SMI('13T.26.002') ou FDS_PROJET_SMI(No='13T.26.002')
KEY_RE = re.compile(r"^(?P<set>[A-Za-z_][A-Za-z0-9_]*)(?:\((?:(?P<prop>[A-Za-z_][A-Za-z0-9_]*)=)?'(?P<key>(?:[^']|'')*)'\))?$")


def odata_error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
        headers={"OData-Version": "4.0"},
    )


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.mapping = load_mapping(settings.mapping_file)
        app.state.bordereau_mapping = load_mapping(settings.bordereau_mapping_file)
        app.state.cache = TTLCache(settings.cache_ttl_seconds)
        app.state.akuiteo = AkuiteoClient(
            base_url=settings.akuiteo_base_url,
            api_token=settings.akuiteo_api_token.get_secret_value(),
            company_code=settings.company_codes[0],
            read_options=settings.read_options,
            page_size=settings.akuiteo_page_size,
            timeout=settings.akuiteo_timeout_seconds,
            max_retries=settings.akuiteo_max_retries,
            transport=transport,
        )
        log.info("Service %s prêt : Akuiteo %s, sociétés %s%s", settings.api_societe, settings.akuiteo_base_url,
                 ",".join(settings.company_codes), " (MODE DÉMO)" if settings.api_demo else "")
        yield
        await app.state.akuiteo.aclose()

    P = settings.prefix  # /api/API_Akuiteo_SMI/<societe>
    app = FastAPI(
        title=f"API Akuiteo SMI - {settings.api_societe}",
        version="2.2.0",
        description="Affaires et bordereaux de prix Akuiteo au format NAV attendu par SMI.",
        lifespan=lifespan,
        # Documentation uniquement si API_DOCS=true (jamais publiée en production sans contrôle).
        docs_url=f"{P}/docs" if settings.api_docs else None,
        redoc_url=f"{P}/redoc" if settings.api_docs else None,
        openapi_url=f"{P}/openapi.json" if settings.api_docs else None,
    )
    app.dependency_overrides[get_settings] = lambda: settings

    # ------------------------------------------------------------------ journalisation
    @app.middleware("http")
    async def access_log(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        log.info(
            "%s %s -> %s en %.0f ms",
            request.method,
            request.url.path + (f"?{request.url.query}" if request.url.query else ""),
            response.status_code,
            (time.perf_counter() - start) * 1000,
        )
        return response

    # ------------------------------------------------------------------ erreurs
    @app.exception_handler(ODataQueryError)
    async def _bad_query(_: Request, exc: ODataQueryError):
        return odata_error(400, "BadRequest", str(exc))

    @app.exception_handler(AkuiteoError)
    async def _akuiteo(_: Request, exc: AkuiteoError):
        log.error("Erreur Akuiteo : %s", exc.message)
        return odata_error(502, "AkuiteoError", exc.message)

    # ------------------------------------------------------------------ utilitaires
    async def mapped_projects(app_: FastAPI) -> list[dict[str, Any]]:
        mapping: EntityMapping = app_.state.mapping

        async def load() -> list[dict[str, Any]]:
            start = time.perf_counter()
            raw = await app_.state.akuiteo.search_projects()
            rows = mapping.map_many(raw)
            log.info("%d affaires chargées depuis Akuiteo en %.1f s", len(rows), time.perf_counter() - start)
            return rows

        return await app_.state.cache.get_or_load(mapping.entity_set, load)

    # ------------------------------------------------------------------ routes techniques
    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        """Santé locale, utilisée par Restart-Api.ps1 (Rundeck). Non publiée par le reverse proxy."""
        return {"status": "OK", "societe": settings.api_societe}

    @app.get(f"{P}/health/akuiteo", tags=["supervision"], summary="Vérifie le jeton Akuiteo")
    async def health_akuiteo(request: Request, _: str = Depends(require_basic_auth)):
        me = await request.app.state.akuiteo.whoami()
        user = (me or {}).get("user") or me or {}
        return {"status": "OK", "societe": settings.api_societe, "akuiteo_user": user.get("code"),
                "akuiteo_companies": settings.company_codes}

    @app.get(f"{P}/mapping", tags=["supervision"], summary="État du mapping champ par champ")
    async def mapping_status(request: Request, _: str = Depends(require_basic_auth)):
        return {
            request.app.state.mapping.entity_set: request.app.state.mapping.summary(),
            request.app.state.bordereau_mapping.entity_set: request.app.state.bordereau_mapping.summary(),
        }

    @app.post(f"{P}/cache/refresh", tags=["supervision"], summary="Vide le cache pour forcer une relecture d’Akuiteo")
    async def refresh(request: Request, _: str = Depends(require_basic_auth)):
        request.app.state.cache.clear()
        return {"status": "cache vidé"}

    # ------------------------------------------------------------------ lecture Akuiteo (avec cache court)
    async def affair(app_: FastAPI, number: str) -> dict[str, Any] | None:
        """{"company": code société Akuiteo, "row": affaire au format NAV} ou None si introuvable partout.

        L’affaire est cherchée dans chaque société d’AKUITEO_COMPANY_CODES, dans l’ordre ; la société
        trouvée est gardée en cache et réutilisée pour le bordereau de prix.
        """
        mapping: EntityMapping = app_.state.mapping

        async def load() -> dict[str, Any] | None:
            start = time.perf_counter()
            if settings.api_demo:
                code, raw = "DEMO", demo_project(number)
            else:
                code, raw = await app_.state.akuiteo.find_project(number, settings.company_codes)
            log.info("Affaire %s %s en %.0f ms", number,
                     f"trouvée dans la société {code}" if raw else f"introuvable ({','.join(settings.company_codes)})",
                     (time.perf_counter() - start) * 1000)
            return {"company": code, "row": mapping.map_one(raw)} if raw else None

        return await app_.state.cache.get_or_load(f"affaire:{number}", load, settings.lookup_cache_ttl_seconds)

    async def project_by_number(app_: FastAPI, number: str) -> dict[str, Any] | None:
        found = await affair(app_, number)
        return found["row"] if found else None

    async def bordereau_by_project(app_: FastAPI, number: str) -> list[dict[str, Any]] | None:
        """Lignes de bordereau de prix (lignes des devis Akuiteo) au format NAV.

        None si l’affaire est introuvable ; [] si elle existe mais n’a pas de devis retenu.
        Les devis sont cherchés dans la société où l’affaire a été trouvée.
        """
        mapping: EntityMapping = app_.state.bordereau_mapping
        found = await affair(app_, number)
        if found is None:
            return None
        company = found["company"]

        async def load() -> list[dict[str, Any]]:
            start = time.perf_counter()
            if settings.api_demo:
                quotes = demo_quotations(number)
            else:
                quotes = await app_.state.akuiteo.search_quotations_for_project(number, company)
            rows = mapping.map_many(quotation_lines(quotes, number, settings.quotation_state_list))
            log.info("Bordereau %s (%s) : %d devis, %d lignes retenues en %.0f ms", number, company, len(quotes),
                     len(rows), (time.perf_counter() - start) * 1000)
            return rows

        return await app_.state.cache.get_or_load(f"bordereau:{company}:{number}", load,
                                                  settings.lookup_cache_ttl_seconds)

    def context_url(request: Request, company: str, entity_set: str, suffix: str = "") -> str:
        base = settings.public_base_url or str(request.base_url).rstrip("/")
        return f"{base}{P}/ODataV4/$metadata#Company('{company}')/{entity_set}{suffix}"

    def clean_number(raw: str) -> str:
        """Numéro d’affaire tel que saisi dans SMI : espaces et éventuelles quotes retirés."""
        n = raw.strip()
        if len(n) >= 2 and n[0] == n[-1] and n[0] in "'\"":
            n = n[1:-1].strip()
        return n

    # ------------------------------------------------------------------ contrat SMI (guide de déploiement)
    @app.get(
        f"{P}/affaire/{{nom_affaire:path}}",
        tags=["Affaires"],
        summary="Affaire au format NAV FDS_PROJET_SMI",
        description=(
            "Le numéro d’affaire est la dernière partie de l’URL, en clair : "
            f"`{P}/affaire/AVV.13T.01`. L’affaire est cherchée dans les sociétés Akuiteo "
            "configurées (AKUITEO_COMPANY_CODES), dans l’ordre ; l’en-tête de réponse "
            "`X-Akuiteo-Company` indique la société où elle a été trouvée. Réponse au format NAV : "
            "`{\"@odata.context\": …, \"value\": [affaire]}` ; `value` vide si l’affaire est introuvable."
        ),
    )
    async def get_affaire(request: Request, nom_affaire: str, _: str = Depends(require_basic_auth)):
        """Même forme que NAV ($filter=No eq '…') : {"@odata.context": …, "value": [affaire]}.

        Affaire introuvable : 200 avec "value": [] (comportement de NAV, attendu par SMI).
        """
        number = clean_number(nom_affaire)
        found = await affair(request.app, number)
        mapping: EntityMapping = request.app.state.mapping
        headers = {"OData-Version": "4.0"}
        rows: list[dict[str, Any]] = []
        if found is not None:
            rows = [found["row"]]
            headers["X-Akuiteo-Company"] = found["company"]  # société Akuiteo où l’affaire a été trouvée
        # Contexte identique à NAV : Company('FONDASOL') (ODATA_COMPANY_NAME)
        body = {"@odata.context": context_url(request, settings.odata_company_name, mapping.entity_set),
                "value": rows}
        return JSONResponse(body, media_type=ODATA_MEDIA, headers=headers)

    @app.get(
        f"{P}/bordereaux_prix/{{nom_affaire:path}}",
        tags=["Prix"],
        summary="Bordereau de prix de l’affaire au format NAV Bordereau_de_prix",
        description=(
            f"Ex. `{P}/bordereaux_prix/AVV.13T.01`. Lignes des devis Akuiteo de l’affaire "
            "(états QUOTATION_STATES), cherchées dans la société où l’affaire a été trouvée. "
            "`value` est vide si l’affaire n’a pas de devis ou est introuvable (comme NAV)."
        ),
    )
    async def get_bordereaux_prix(request: Request, nom_affaire: str, _: str = Depends(require_basic_auth)):
        number = clean_number(nom_affaire)
        rows = await bordereau_by_project(request.app, number)
        found = await affair(request.app, number)
        mapping: EntityMapping = request.app.state.bordereau_mapping
        headers = {"OData-Version": "4.0"}
        if found is not None:
            headers["X-Akuiteo-Company"] = found["company"]  # société Akuiteo où l’affaire a été trouvée
        # Comme NAV : Company('FONDASOL') ; affaire introuvable ou sans devis -> 200 avec "value": []
        body = {"@odata.context": context_url(request, settings.odata_company_name, mapping.entity_set),
                "value": rows or []}
        return JSONResponse(body, media_type=ODATA_MEDIA, headers=headers)

    # ------------------------------------------------------------------ compatibilité NAV (OData)
    @app.get(
        f"{P}/ODataV4/Company('{{company}}')/{{resource}}",
        tags=["OData (compatibilité NAV)"],
        summary="Affaire (FDS_PROJET_SMI) ou bordereau de prix (Bordereau_de_prix) au format NAV",
        description=(
            "Usage SMI : l’utilisateur saisit un numéro d’affaire, SMI appelle "
            "`FDS_PROJET_SMI?$filter=No eq '13T.26.002'` (ou `FDS_PROJET_SMI('13T.26.002')`). "
            "Le service lit cette affaire dans Akuiteo avec tous ses détails et la renvoie au format NAV.\n\n"
            "Bordereau de prix : `Bordereau_de_prix?$filter=Job_No eq 'AVV.13T.01'` renvoie les lignes "
            "des devis Akuiteo de l’affaire (filtres complémentaires possibles, ex. `and Job_Task_No eq 'GT'`).\n\n"
            "**Affaire + bordereau en un seul appel** : `FDS_PROJET_SMI('AVV.13T.01')?$expand=Bordereau_de_prix` "
            "(ou `$filter=No eq 'AVV.13T.01'&$expand=Bordereau_de_prix`) : les 39 champs de l’affaire, "
            "plus un tableau `Bordereau_de_prix` avec les lignes au format NAV."
        ),
        response_class=JSONResponse,
    )
    async def odata_resource(
        request: Request,
        company: str,
        resource: str,
        _: str = Depends(require_basic_auth),
        # Déclarés pour qu’ils apparaissent dans /docs ; la lecture se fait via request.query_params.
        filter_: str | None = Query(None, alias="$filter", description="Ex. No eq '13T.26.002' ou Job_No eq 'AVV.13T.01'"),
        select: str | None = Query(None, alias="$select", description="Champs à renvoyer, séparés par des virgules"),
        orderby: str | None = Query(None, alias="$orderby", description="Ex. Job_Task_No asc"),
        top: str | None = Query(None, alias="$top", description="Nombre maximum de lignes"),
        skip: str | None = Query(None, alias="$skip", description="Nombre de lignes à sauter"),
        count: str | None = Query(None, alias="$count", description="true pour ajouter @odata.count"),
        expand: str | None = Query(
            None, alias="$expand",
            description="Bordereau_de_prix : renvoie l’affaire ET son bordereau de prix en un seul appel",
        ),
    ):
        if company != settings.odata_company_name:
            return odata_error(404, "NotFound", f"Société inconnue : {company}")
        params = dict(request.query_params)
        # Tolérance : options OData saisies dans le champ resource de /docs
        # (« Bordereau_de_prix?$filter=Job_No eq 'X' ») ; les vrais paramètres de requête restent prioritaires.
        if "?" in resource:
            resource, extra = resource.split("?", 1)
            for k, v in parse_qsl(extra.strip().rstrip('"').strip(), keep_blank_values=True):
                params.setdefault(k, v)
        resource = resource.strip()
        m = KEY_RE.match(resource)
        sets = {request.app.state.mapping.entity_set: request.app.state.mapping,
                request.app.state.bordereau_mapping.entity_set: request.app.state.bordereau_mapping}
        if not m or m.group("set") not in sets:
            return odata_error(404, "NotFound", f"Ressource inconnue : {resource}")
        mapping: EntityMapping = sets[m.group("set")]
        if mapping is request.app.state.bordereau_mapping:
            return await bordereau_resource(request, company, m, mapping, params)
        if m.group("prop") and m.group("prop") != mapping.key:
            return odata_error(400, "BadRequest", f"La clé de {mapping.entity_set} est {mapping.key}")
        headers = {"OData-Version": "4.0"}
        fields = [f.name for f in mapping.fields]
        query = parse_query(params, fields, mapping.key)
        bordereau_set = request.app.state.bordereau_mapping.entity_set
        expands = [e.strip() for e in (params.get("$expand") or "").split(",") if e.strip()]
        unknown = [e for e in expands if e != bordereau_set]
        if unknown:
            return odata_error(400, "BadRequest", f"$expand inconnu : {', '.join(unknown)} (possible : {bordereau_set})")
        with_bordereau = bool(expands)

        async def lookup(number: str) -> dict[str, Any] | None:
            """L’affaire, et si $expand=Bordereau_de_prix son bordereau (les deux lus en parallèle dans Akuiteo)."""
            if not with_bordereau:
                return await project_by_number(request.app, number)
            row, lines = await asyncio.gather(project_by_number(request.app, number),
                                              bordereau_by_project(request.app, number))
            return None if row is None else {**row, bordereau_set: lines or []}

        def selected(row: dict[str, Any]) -> dict[str, Any]:
            if not query.select:
                return row
            out = {k: row.get(k) for k in query.select}
            if with_bordereau:
                out[bordereau_set] = row.get(bordereau_set, [])
            return out

        # 1) Accès direct par clé : FDS_PROJET_SMI('13T.26.002') -> un objet (pas de tableau)
        if m.group("key") is not None:
            number = m.group("key").replace("''", "'").strip()
            row = await lookup(number)
            if row is None:
                return odata_error(404, "NotFound", f"Affaire {number} introuvable dans Akuiteo")
            row = selected(row)
            body = {"@odata.context": context_url(request, company, mapping.entity_set, "/$entity"), **row}
            return JSONResponse(body, media_type=ODATA_MEDIA, headers=headers)

        # 2) Recherche par numéro : $filter=No eq '13T.26.002' -> tableau value (comme NAV)
        if query.key_value is not None:
            row = await lookup(str(query.key_value).strip())
            rows = [row] if row else []
        # 3) Liste complète : désactivée par défaut, SMI interrogeant affaire par affaire
        elif settings.allow_full_list:
            rows = await mapped_projects(request.app)
        else:
            return odata_error(
                400,
                "BadRequest",
                f"Indiquez un numéro d’affaire : ?$filter={mapping.key} eq '13T.26.002' "
                f"ou {mapping.entity_set}('13T.26.002'). La liste complète est désactivée (ALLOW_FULL_LIST).",
            )

        select, query.select = query.select, None  # $select appliqué après, pour garder le bordereau
        value, total = query.apply(rows)
        query.select = select
        value = [selected(r) for r in value]
        body: dict[str, Any] = {"@odata.context": context_url(request, company, mapping.entity_set)}
        if query.count:
            body["@odata.count"] = total
        body["value"] = value
        return JSONResponse(body, media_type=ODATA_MEDIA, headers=headers)

    async def bordereau_resource(request: Request, company: str, m: re.Match, mapping: EntityMapping,
                                 params: dict[str, str]):
        headers = {"OData-Version": "4.0"}
        query = parse_query(params, [f.name for f in mapping.fields], mapping.key)
        if m.group("key") is not None or query.key_value is None:
            return odata_error(
                400, "BadRequest",
                f"Indiquez un numéro d’affaire : {mapping.entity_set}?$filter={mapping.key} eq 'AVV.13T.01'",
            )
        rows = await bordereau_by_project(request.app, str(query.key_value).strip()) or []
        value, total = query.apply(rows)
        body: dict[str, Any] = {"@odata.context": context_url(request, company, mapping.entity_set)}
        if query.count:
            body["@odata.count"] = total
        body["value"] = value
        return JSONResponse(body, media_type=ODATA_MEDIA, headers=headers)

    return app


def get_app() -> FastAPI:  # point d’entrée : uvicorn main:app (main.py à la racine) ou app.main:get_app --factory
    return create_app()
