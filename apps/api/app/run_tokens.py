import hashlib
import secrets


def generate_token() -> str:
    """Return a new random 256-bit run token."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Return the SHA-256 hex of a token, the only form that is stored.

    A slow password hash isn't needed: a 256-bit random token can't be guessed.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def mask_token(token: str) -> str:
    """Return a form of the token that is safe to log."""
    return f"{token[:4]}..."
