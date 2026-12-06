import getpass

from dashboard_auth import hash_password

MIN_PASSWORD_LENGTH = 8


def main():
    username = input("Identifiant du dashboard : ").strip()
    if not username or any(character in username for character in "\r\n="):
        raise SystemExit("Identifiant invalide.")

    password = getpass.getpass("Mot de passe (8 caractères minimum) : ")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit("Choisis un mot de passe d'au moins 8 caractères.")

    confirmation = getpass.getpass("Confirme le mot de passe : ")
    if password != confirmation:
        raise SystemExit("Les mots de passe ne correspondent pas.")

    print("\nAjoute ces deux lignes à keys.txt :")
    print(f"DASHBOARD_USERNAME={username}")
    print(f"DASHBOARD_PASSWORD_HASH={hash_password(password)}")
    print("Le mot de passe lui-même n'est pas enregistré.")


if __name__ == "__main__":
    main()
