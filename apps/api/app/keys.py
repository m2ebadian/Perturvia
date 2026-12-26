"""Manage API keys from the command line."""

import argparse

from app.api_keys import create_service_key
from app.database.session import get_session_factory


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.keys", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    create_service = commands.add_parser("create-service", help="create a service key")
    create_service.add_argument("--name", required=True, help='a label, for example "web"')

    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.command == "create-service":
        with get_session_factory()() as db:
            key = create_service_key(db, args.name)
        # Printed, never logged: logs are kept and may be read by others.
        print(key)
        print("Save this key now. It won't be shown again.")


if __name__ == "__main__":
    main()
