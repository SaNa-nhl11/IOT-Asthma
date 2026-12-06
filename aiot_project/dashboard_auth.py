import hashlib
import hmac
import os

HASH_SCHEME = "pbkdf2_sha256"
HASH_ITERATIONS = 600_000
SALT_LENGTH = 16
HASH_LENGTH = 32
MAX_HASH_ITERATIONS = 2_000_000


class PasswordHashError(ValueError):
    pass


def hash_password(password):
    if not password:
        raise ValueError("Le mot de passe ne peut pas être vide.")

    salt = os.urandom(SALT_LENGTH)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, HASH_ITERATIONS, dklen=HASH_LENGTH
    )
    return (
        f"{HASH_SCHEME}${HASH_ITERATIONS}${salt.hex()}${password_hash.hex()}"
    )


def verify_password(password, encoded_hash):
    try:
        scheme, iterations_text, salt_text, expected_text = encoded_hash.split("$")
        iterations = int(iterations_text)
        salt = bytes.fromhex(salt_text)
        expected_hash = bytes.fromhex(expected_text)
    except (AttributeError, TypeError, ValueError) as exc:
        raise PasswordHashError("Format de hash de mot de passe invalide.") from exc

    if (
        scheme != HASH_SCHEME
        or not HASH_ITERATIONS <= iterations <= MAX_HASH_ITERATIONS
        or len(salt) != SALT_LENGTH
        or len(expected_hash) != HASH_LENGTH
    ):
        raise PasswordHashError("Configuration du hash de mot de passe invalide.")

    actual_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, dklen=HASH_LENGTH
    )
    return hmac.compare_digest(actual_hash, expected_hash)
