"""Authentification HTTP Basic des appels entrants (SMI -> ce service).

Le mot de passe est vérifié contre un hash Argon2id (API_PASSWORD_HASH). La vérification est faite
même si le nom d’utilisateur est faux, pour ne rien révéler par le temps de réponse.
Fonction synchrone : FastAPI l’exécute dans un thread, le calcul Argon2 ne bloque pas les autres appels.
"""
import logging
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from .config import Settings, get_settings

log = logging.getLogger("security")
basic = HTTPBasic(auto_error=False, realm="API Akuiteo SMI")
_ph = PasswordHasher()
# Hash factice : la vérification coûte le même temps quand aucun identifiant n’est fourni.
_DUMMY = _ph.hash("dummy-password-not-used")


def _password_ok(settings: Settings, password: str) -> bool:
    if settings.api_password_hash is not None:
        try:
            return _ph.verify(settings.api_password_hash.get_secret_value(), password)
        except (VerificationError, InvalidHashError):
            return False
    # Développement uniquement (aucun hash fourni) : comparaison à temps constant.
    return secrets.compare_digest(password.encode(), settings.api_password.get_secret_value().encode())  # type: ignore[union-attr]


def require_basic_auth(
    credentials: HTTPBasicCredentials | None = Depends(basic),
    settings: Settings = Depends(get_settings),
) -> str:
    if credentials is None:
        try:
            _ph.verify(_DUMMY, "x")
        except VerificationError:
            pass
        ok = False
    else:
        user_ok = secrets.compare_digest(credentials.username.encode(), settings.api_username.encode())
        pwd_ok = _password_ok(settings, credentials.password)
        ok = user_ok and pwd_ok
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username  # type: ignore[union-attr]
