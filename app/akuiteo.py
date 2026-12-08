"""Client Akuiteo : authentification par jeton API, pagination, reprises sur erreur."""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

import httpx

log = logging.getLogger("akuiteo")

RETRY_STATUSES = {429, 500, 502, 503, 504}


class AkuiteoError(Exception):
    """Erreur renvoyée par Akuiteo ou impossibilité de le joindre."""

    def __init__(self, message: str, status_code: int | None = None, akuiteo_ref: str | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.akuiteo_ref = akuiteo_ref


class AkuiteoClient:
    def __init__(
        self,
        base_url: str,
        api_token: str,
        company_code: str,
        read_options: list[str],
        page_size: int = 500,
        timeout: float = 60.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.company_code = company_code
        self.read_options = read_options
        self.page_size = page_size
        self.max_retries = max_retries
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout, connect=10.0),
            transport=transport,
            headers={
                # Le jeton n’est jamais journalisé.
                "Authorization": f"Bearer {api_token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ bas niveau
    async def _request(self, method: str, path: str, company: str | None = None, **kwargs: Any) -> Any:
        """Appel Akuiteo. `company` : code société envoyé dans X-Company-code (sinon la société par défaut)."""
        headers = {**kwargs.pop("headers", {}), "X-Company-code": company or self.company_code}
        kwargs["headers"] = headers
        delay = 1.0
        for attempt in range(1, self.max_retries + 2):
            try:
                resp = await self._http.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                if attempt > self.max_retries:
                    raise AkuiteoError(f"Akuiteo injoignable : {exc.__class__.__name__}") from exc
                log.warning("Akuiteo injoignable (%s), nouvel essai %d/%d", exc.__class__.__name__, attempt, self.max_retries)
            else:
                if resp.status_code < 400:
                    return resp.json() if resp.content else None
                if resp.status_code in RETRY_STATUSES and attempt <= self.max_retries:
                    log.warning("Akuiteo %s sur %s, nouvel essai %d/%d", resp.status_code, path, attempt, self.max_retries)
                else:
                    raise self._to_error(resp)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)
        raise AkuiteoError("Nombre maximal de tentatives atteint")  # pragma: no cover

    @staticmethod
    def _to_error(resp: httpx.Response) -> AkuiteoError:
        message, ref = resp.reason_phrase, None
        try:
            body = resp.json()
            message = body.get("message") or message
            if "Reference:" in message:
                ref = message.split("Reference:")[-1].strip()
        except ValueError:
            pass
        hints = {
            401: "jeton API invalide, expiré ou révoqué",
            403: "droits insuffisants pour le compte technique",
            404: "ressource introuvable",
        }
        hint = hints.get(resp.status_code)
        full = f"Akuiteo {resp.status_code} : {message}" + (f" ({hint})" if hint else "")
        return AkuiteoError(full, resp.status_code, ref)

    # ------------------------------------------------------------------ affaires
    def _criteria(self, criteria: dict[str, Any] | None) -> dict[str, Any]:
        # Akuiteo exige au moins un critère : par défaut, toutes les affaires.
        body = dict(criteria or {"id": {"operator": "LIKE", "value": "*"}})
        if self.read_options:
            body["readOption"] = {"options": self.read_options}
        return body

    async def search_projects(
        self, criteria: dict[str, Any] | None = None, max_items: int | None = None, company: str | None = None
    ) -> list[dict[str, Any]]:
        """Toutes les affaires correspondant aux critères, page par page (max_items pour s’arrêter avant)."""
        body = self._criteria(criteria)
        results: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = await self._request(
                "POST",
                "/projectmanagement/projects/search",
                company=company,
                params={"limit": self.page_size, "offset": offset},
                json=body,
            )
            page = page or []
            results.extend(page)
            log.debug("Page Akuiteo offset=%d : %d affaires", offset, len(page))
            if len(page) < self.page_size or (max_items and len(results) >= max_items):
                break
            offset += self.page_size
        return results[:max_items] if max_items else results

    async def get_project(self, project_id: str, company: str | None = None) -> dict[str, Any] | None:
        """Une affaire avec tous ses détails, via POST /projects/{id}/read.

        Testé sur fondasol-test : /read charge l’adresse (readOption ADDRESS), contrairement à /search.
        Renvoie None si le numéro n’existe pas (404 Akuiteo).
        """
        try:
            project = await self._request(
                "POST",
                f"/projectmanagement/projects/{quote(project_id, safe='')}/read",
                company=company,
                json={"options": self.read_options},
            )
        except AkuiteoError as exc:
            if exc.status_code == 404:
                return None
            raise
        if not project:
            return None
        await self._complete_customers(project, company)
        return project

    async def find_project(
        self, project_id: str, companies: list[str]
    ) -> tuple[str, dict[str, Any]] | tuple[None, None]:
        """Cherche l’affaire dans chaque société, dans l’ordre (ex. FONDA, puis SENEG, puis les autres).

        Renvoie (code société, affaire) à la première société où elle existe, sinon (None, None).
        Une société refusée au compte technique (403) est ignorée avec un avertissement.
        Si Akuiteo renvoie une affaire d’une autre société (companyCode différent), elle est ignorée.
        """
        for code in companies:
            try:
                project = await self.get_project(project_id, company=code)
            except AkuiteoError as exc:
                if exc.status_code == 403:
                    log.warning("Société %s refusée au compte technique (403) : ignorée", code)
                    continue
                raise
            if project is None:
                continue
            found = str(project.get("companyCode") or code).upper()
            if found != code:
                log.warning("Affaire %s renvoyée pour %s mais rattachée à %s : ignorée", project_id, code, found)
                continue
            return code, project
        return None, None

    async def get_customer(self, customer_id: str, company: str | None = None) -> dict[str, Any] | None:
        """Fiche client complète : GET /crm/customers/{customer_id}. None si 404."""
        try:
            return await self._request("GET", f"/crm/customers/{quote(str(customer_id), safe='')}", company=company)
        except AkuiteoError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def _complete_customers(self, project: dict[str, Any], company: str | None = None) -> None:
        """Si l’affaire ne renvoie que customerId / endCustomerId (objet à null),
        on va chercher la fiche client dans le CRM. Un seul appel si client = client final."""
        fetched: dict[str, Any] = {}
        for key in ("customer", "endCustomer"):
            cid = project.get(f"{key}Id")
            if project.get(key) or not cid:
                continue
            if cid not in fetched:
                fetched[cid] = await self.get_customer(cid, company)
            project[key] = fetched[cid]

    # ------------------------------------------------------------------ devis (bordereaux de prix)
    QUOTATION_LINE_OPTIONS = ["PROJECT", "LINE_PROJECT", "LINE_PHASE", "LINE_SUB_PHASE", "LINE_ITEM"]

    async def search_quotations_for_project(self, project_id: str, company: str | None = None) -> list[dict[str, Any]]:
        """Tous les devis ayant au moins une ligne sur l’affaire, lignes incluses (POST /sales/quotations/search).

        Testé sur fondasol : le filtre lineCriteria.projectCriteria.id renvoie bien les devis de l’affaire.
        Si la recherche ne charge pas les articles / phases des lignes, on relit le devis par /read.
        """
        body = {
            "lineCriteria": {"projectCriteria": {"id": {"operator": "IS", "value": project_id}}},
            "readOption": {"options": self.QUOTATION_LINE_OPTIONS},
        }
        quotes: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = await self._request(
                "POST", "/sales/quotations/search", company=company,
                params={"limit": self.page_size, "offset": offset}, json=body,
            ) or []
            quotes.extend(page)
            if len(page) < self.page_size:
                break
            offset += self.page_size
        out = []
        for q in quotes:
            lines = q.get("lines") or []
            incomplete = any((l.get("itemId") and not l.get("item")) or (l.get("phaseId") and not l.get("phase"))
                             for l in lines)
            if incomplete:
                q = await self.read_quotation(q["id"], company) or q
            out.append(q)
        return out

    async def read_quotation(self, quotation_id: str, company: str | None = None) -> dict[str, Any] | None:
        """Un devis avec ses lignes, articles et phases (POST /sales/quotations/{id}/read)."""
        try:
            return await self._request(
                "POST", f"/sales/quotations/{quote(quotation_id, safe='')}/read", company=company,
                json={"options": self.QUOTATION_LINE_OPTIONS},
            )
        except AkuiteoError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def whoami(self) -> dict[str, Any]:
        return await self._request("GET", "/security/users/me")
