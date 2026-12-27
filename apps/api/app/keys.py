"""Manage API keys and users from the command line."""

import argparse
import sys

from sqlalchemy import func, select

from app.api_keys import create_service_key
from app.database.session import get_session_factory
from app.models.api_key import ApiKey
from app.models.user import User


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.keys", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    create_service = commands.add_parser("create-service", help="create a service key")
    create_service.add_argument("--name", required=True, help='a label, for example "web"')

    revoke = commands.add_parser("revoke", help="revoke a service key")
    revoke.add_argument("--prefix", required=True, help="the first 8 characters of the key")

    disable_user = commands.add_parser("disable-user", help="disable a user's account")
    user = disable_user.add_mutually_exclusive_group(required=True)
    user.add_argument("--name", help="the user's GitHub username")
    user.add_argument("--github-id", help="the user's numeric GitHub id")

    return parser.parse_args()


def create_service(name: str) -> None:
    with get_session_factory()() as db:
        key = create_service_key(db, name)
    # Printed, never logged: logs are kept and may be read by others.
    print(key)
    print("Save this key now. It won't be shown again.")


def revoke_service(prefix: str) -> None:
    """Revoke the one active service key with this prefix, or exit with an error."""
    with get_session_factory()() as db:
        keys = db.scalars(
            select(ApiKey)
            .where(ApiKey.kind == "service", ApiKey.prefix == prefix, ApiKey.revoked_at.is_(None))
            .order_by(ApiKey.created_at)
        ).all()
        if not keys:
            # The prefix isn't repeated: it could be a whole key, pasted by mistake.
            sys.exit("No active service key has this prefix.")
        if len(keys) > 1:
            matches = "\n".join(f"  {key.name}, created {key.created_at}" for key in keys)
            sys.exit(f"Several service keys have this prefix, so none was revoked:\n{matches}")

        name = keys[0].name
        keys[0].revoked_at = func.now()
        db.commit()
    print(f"Revoked the service key {name!r}.")


def disable_user(name: str | None, github_id: str | None) -> None:
    """Disable the one user with this username or GitHub id, or exit with an error."""
    if github_id is not None:
        matches_user = (User.provider == "github") & (User.provider_user_id == github_id)
    else:
        matches_user = func.lower(User.display_name) == name.lower()

    with get_session_factory()() as db:
        users = db.scalars(select(User).where(matches_user).order_by(User.created_at)).all()
        if not users:
            sys.exit("No such user.")
        # Names aren't unique: GitHub lets someone else take a name after a rename.
        if len(users) > 1:
            matches = "\n".join(
                f"  GitHub id {user.provider_user_id}, created {user.created_at}" for user in users
            )
            sys.exit(
                "Several users have this name, so none was disabled. "
                f"Use --github-id to choose one:\n{matches}"
            )

        username = users[0].display_name
        # An account that is already disabled keeps its first time.
        if users[0].disabled_at is None:
            users[0].disabled_at = func.now()
            db.commit()
    print(f"Disabled the user {username!r}.")


def main() -> None:
    args = parse_args()
    if args.command == "create-service":
        create_service(args.name)
    elif args.command == "revoke":
        revoke_service(args.prefix)
    elif args.command == "disable-user":
        disable_user(args.name, args.github_id)


if __name__ == "__main__":
    main()
