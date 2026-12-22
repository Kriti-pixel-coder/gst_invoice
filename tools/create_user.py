"""Add a staff or admin account from the command line:

    python -m tools.create_user priya@firm.in --role admin
"""

import argparse
import getpass
import sys

from app.services import auth
from app.storage.db import init_db, make_engine, session_scope


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email")
    parser.add_argument("--role", choices=auth.ROLES, default="staff")
    args = parser.parse_args(argv)
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat the password: "):
        print("The two passwords are not the same.", file=sys.stderr)
        return 1
    engine = make_engine()
    init_db(engine)
    try:
        with session_scope(engine) as s:
            account = auth.create_user(s, args.email, password, args.role)
    except auth.AuthError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Created {account.role} account for {account.email}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
