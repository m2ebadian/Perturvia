"""Creates API keys. Only a key's hash is stored, never the key itself."""

import secrets

from sqlalchemy.orm import Session

from app.models.api_key import ApiKey
from app.models.user import User
from app.run_tokens import hash_token

KEY_PREFIX = "pvk_"
# How many characters after KEY_PREFIX are safe to show.
SHOWN_CHARS = 4


def generate_key() -> str:
    """Return a new random 256-bit API key."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


def display_prefix(key: str) -> str:
    """Return the start of a key, which is safe to store and show."""
    return key[: len(KEY_PREFIX) + SHOWN_CHARS]


def create_service_key(db: Session, name: str) -> str:
    """Save a new service key and return it.

    This is the only time the key is available. It can't be recovered later.
    """
    key = generate_key()
    db.add(ApiKey(kind="service", name=name, prefix=display_prefix(key), key_hash=hash_token(key)))
    db.commit()
    return key


def create_personal_key(db: Session, user: User, name: str) -> tuple[ApiKey, str]:
    """Save a new personal key for the user, and return its row and the key.

    This is the only time the key is available. It can't be recovered later.
    """
    key = generate_key()
    api_key = ApiKey(
        kind="personal",
        user_id=user.id,
        name=name,
        prefix=display_prefix(key),
        key_hash=hash_token(key),
    )
    db.add(api_key)
    db.commit()
    return api_key, key
