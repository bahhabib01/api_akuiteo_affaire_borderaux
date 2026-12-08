"""Génère le hash Argon2id d’un mot de passe Basic pour API_PASSWORD_HASH.

    .\.venv\Scripts\python.exe -m scripts.hash_password

Le mot de passe n’est pas affiché ; copier uniquement le hash dans config/<societe>.env, entre quotes simples.
"""
from getpass import getpass

from argon2 import PasswordHasher


def main() -> None:
    pwd = getpass("Mot de passe : ")
    if len(pwd) < 16:
        raise SystemExit("Mot de passe trop court : 16 caractères minimum (aléatoire, différent par société).")
    if pwd != getpass("Confirmation : "):
        raise SystemExit("Les deux saisies diffèrent.")
    print(PasswordHasher().hash(pwd))


if __name__ == "__main__":
    main()
