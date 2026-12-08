"""Configuration du service.

Chaque service Windows (une instance par société : fondasol, enviroc, senegal) lit son propre fichier
de configuration, désigné par la variable d’environnement API_CONFIG_FILE (ex. config\fondasol.env, fourni par NSSM).
Sans API_CONFIG_FILE, le fichier .env du dossier courant est utilisé (poste de développement).
"""
import os
from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

SOCIETES = ("fondasol", "enviroc", "senegal")

# Options de lecture Akuiteo utiles au mapping. FORM_CONFIG est interdit dans une recherche.
DEFAULT_READ_OPTIONS = (
    "CUSTOMER,END_CUSTOMER,MANAGER,PROD_MANAGER,SALES_MANAGER,PROJECT_STATE,"
    "COMPANY,ENTITY,DEPARTMENT,ACTIVITY,PROJECT_GROUP,PREVIOUS_PROJECT,"
    "ADDRESS,CUSTOM_DATA,CHANGE_TRACKING,PROJECT_CATEGORY"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=os.environ.get("API_CONFIG_FILE", ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # --- Instance (une par société, cf. guide de déploiement) ---
    api_societe: str  # obligatoire : fondasol, enviroc ou senegal
    api_docs: bool = False   # documentation /docs (test uniquement)
    api_demo: bool = False   # réponses fictives, sans appel à Akuiteo (recette du déploiement)

    # --- Akuiteo (source) ---
    akuiteo_base_url: str = "https://fondasol-test.myakuiteo.com/akuiteo/rest"
    akuiteo_api_token: SecretStr
    # Sociétés Akuiteo interrogées, dans l’ordre : l’affaire est cherchée dans la première,
    # puis dans les suivantes tant qu’elle n’est pas trouvée. Ex. FONDA,SENEG,MAROC
    akuiteo_company_codes: str = Field(
        "FONDA", validation_alias=AliasChoices("akuiteo_company_codes", "akuiteo_company_code")
    )
    akuiteo_read_options: str = DEFAULT_READ_OPTIONS
    akuiteo_page_size: int = 500
    akuiteo_timeout_seconds: float = 60.0
    akuiteo_max_retries: int = 3

    # --- API exposée à SMI ---
    api_username: str
    # Production : hash Argon2id du mot de passe (scripts/hash_password.py). Le mot de passe en clair
    # (API_PASSWORD) n’est accepté qu’en développement, si aucun hash n’est fourni.
    api_password_hash: SecretStr | None = None
    api_password: SecretStr | None = None
    odata_company_name: str = "FONDASOL"
    public_base_url: str = ""  # ex. https://smi-akuiteo.fondasol.fr ; vide = déduit de la requête

    # --- Fonctionnement ---
    cache_ttl_seconds: int = 300          # cache de la liste complète (si autorisée)
    lookup_cache_ttl_seconds: int = 60    # cache d’une affaire consultée par son numéro
    allow_full_list: bool = False         # SMI interroge affaire par affaire : liste complète désactivée par défaut
    mapping_file: str = "mapping/fds_projet_smi.yaml"
    bordereau_mapping_file: str = "mapping/bordereau_de_prix.yaml"
    # États de devis Akuiteo repris dans le bordereau de prix (SIGNED = signé, VALIDATED = validé).
    quotation_states: str = "SIGNED,VALIDATED"
    log_level: str = "INFO"

    @field_validator("akuiteo_base_url", "public_base_url")
    @classmethod
    def _no_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Service Windows (API_CONFIG_FILE fourni par NSSM) : le service charge UNIQUEMENT son fichier,
        # comme dotenv_values() dans le guide ; les variables d’environnement de la machine sont ignorées.
        if os.environ.get("API_CONFIG_FILE"):
            return (init_settings, dotenv_settings)
        # Poste de développement : variables d’environnement, puis fichier .env.
        return (init_settings, env_settings, dotenv_settings)

    @field_validator("api_societe")
    @classmethod
    def _societe(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in SOCIETES:
            raise ValueError(f"API_SOCIETE doit valoir {', '.join(SOCIETES)}")
        return v

    @model_validator(mode="after")
    def _credentials(self):
        if not self.api_username or not (self.api_password_hash or self.api_password):
            raise ValueError("Identifiants manquants : API_USERNAME et API_PASSWORD_HASH sont obligatoires")
        if self.api_password_hash:
            from argon2 import extract_parameters
            try:
                extract_parameters(self.api_password_hash.get_secret_value())  # échec immédiat si hash invalide
            except Exception as exc:
                raise ValueError("API_PASSWORD_HASH n’est pas un hash Argon2 valide") from exc
        if not self.company_codes:
            raise ValueError("AKUITEO_COMPANY_CODES est vide")
        return self

    @property
    def company_codes(self) -> list[str]:
        """Codes société Akuiteo, dans l’ordre de recherche, sans doublon."""
        out: list[str] = []
        for c in self.akuiteo_company_codes.split(","):
            c = c.strip().upper()
            if c and c != "*****" and c not in out:
                out.append(c)
        return out

    @property
    def prefix(self) -> str:
        return f"/api/API_Akuiteo_SMI/{self.api_societe}"

    @field_validator("akuiteo_page_size")
    @classmethod
    def _page_size(cls, v: int) -> int:
        if not 1 <= v <= 1000:
            raise ValueError("akuiteo_page_size doit être compris entre 1 et 1000")
        return v

    @property
    def read_options(self) -> list[str]:
        opts = [o.strip().upper() for o in self.akuiteo_read_options.split(",") if o.strip()]
        return [o for o in opts if o != "FORM_CONFIG"]


    @property
    def quotation_state_list(self) -> list[str]:
        return [x.strip().upper() for x in self.quotation_states.split(",") if x.strip()]


@lru_cache
def get_settings() -> Settings:
    # Lu au démarrage du processus : NSSM fournit API_CONFIG_FILE à chaque service Windows.
    path = os.environ.get("API_CONFIG_FILE")
    if path and not os.path.isfile(path):
        # Comme le guide : échec immédiat plutôt qu’un démarrage avec une configuration par défaut.
        raise RuntimeError(f"Fichier de configuration introuvable : {path}")
    return Settings(_env_file=path or ".env")  # type: ignore[call-arg]
