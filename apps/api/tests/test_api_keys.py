from sqlalchemy import select, text

from app.api_keys import create_service_key, display_prefix, generate_key
from app.models.api_key import ApiKey
from app.run_tokens import hash_token


def test_generated_key_has_prefix_and_length():
    key = generate_key()

    assert key.startswith("pvk_")
    # 32 random bytes are 43 characters in URL-safe base64.
    assert len(key) == len("pvk_") + 43


def test_generated_keys_are_different():
    assert generate_key() != generate_key()


def test_display_prefix_is_the_first_8_characters():
    assert display_prefix("pvk_abcdefgh") == "pvk_abcd"


def test_create_service_key_stores_the_key_details(db_session_factory):
    with db_session_factory() as db:
        key = create_service_key(db, "web")

    # A new session reads what was committed.
    with db_session_factory() as db:
        row = db.scalars(select(ApiKey)).one()
    assert row.kind == "service"
    assert row.user_id is None
    assert row.name == "web"
    assert row.prefix == display_prefix(key)
    assert row.key_hash == hash_token(key)


def test_raw_key_is_not_stored(db_session_factory):
    with db_session_factory() as db:
        key = create_service_key(db, "web")

    # SELECT * also covers columns added later.
    with db_session_factory() as db:
        row = db.execute(text("SELECT * FROM api_keys")).mappings().one()
    secret = key.removeprefix("pvk_")
    for column, value in row.items():
        assert secret not in str(value), column
