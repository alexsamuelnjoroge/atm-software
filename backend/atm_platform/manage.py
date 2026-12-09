"""Administration from the command line, for tasks that can't go through the
API (such as creating the first admin, or recovering a locked-out admin).

    atm-manage create-user --email ops@example.com --name "Ops Lead" --role admin
    atm-manage reset-password --email ops@example.com
    atm-manage list-users

Passwords are prompted for, or read from standard input with --password-stdin
(for scripts). Uses the same ATM_* settings as the server.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from .auth import ROLES, audit, create_user, hash_password, normalize_email, password_problem, revoke_user_sessions
from .config import Settings
from .db import Base, make_engine
from .models import User


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("Password: ")
        if getpass.getpass("Repeat password: ") != password:
            raise SystemExit("Passwords don't match.")
    problem = password_problem(password)
    if problem:
        raise SystemExit(problem)
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="atm-manage", description="ATM platform administration.")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create-user", help="add a user")
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--role", choices=ROLES, required=True)
    create.add_argument("--phone", help="for SMS alerts, e.g. +254712345678")
    create.add_argument("--password-stdin", action="store_true", help="read the password from standard input")

    reset = sub.add_parser("reset-password", help="set a new password, unlock and enable the account")
    reset.add_argument("--email", required=True)
    reset.add_argument("--password-stdin", action="store_true")

    sub.add_parser("list-users", help="list users")

    args = parser.parse_args(argv)
    settings = Settings()
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)

    with sessionmaker(engine)() as session:
        if args.command == "create-user":
            if session.scalar(select(User.id).where(User.email == normalize_email(args.email))):
                raise SystemExit(f"A user with email {args.email} already exists.")
            password = _read_password(args.password_stdin)
            try:
                user = create_user(
                    session, email=args.email, name=args.name, role=args.role, password=password, phone=args.phone
                )
            except ValueError as e:
                raise SystemExit(str(e)) from None
            audit(session, "user.created", actor_email="(command line)", target=user.email, detail={"role": user.role})
            session.commit()
            print(f"Created {user.role} {user.email}.")

        elif args.command == "reset-password":
            user = session.scalar(select(User).where(User.email == normalize_email(args.email)))
            if user is None:
                raise SystemExit(f"No user with email {args.email}.")
            user.password_hash = hash_password(_read_password(args.password_stdin))
            user.disabled = False
            user.failed_logins = 0
            user.locked_until = None
            revoke_user_sessions(session, user.id)
            audit(session, "user.updated", actor_email="(command line)", target=user.email, detail={"password": "reset"})
            session.commit()
            print(f"Password reset for {user.email}; the account is enabled and unlocked.")

        elif args.command == "list-users":
            for u in session.scalars(select(User).order_by(User.email)):
                state = "disabled" if u.disabled else "active"
                print(f"{u.id:>4}  {u.email:<36} {u.role:<9} {state:<9} {u.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
