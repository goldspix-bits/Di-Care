"""Set up an installation. See deploy/install/README.md.

python -m app.setup prepare
python -m app.setup account LOGIN FIRST_NAME LAST_NAME
python -m app.setup first CENTRE_FILE --admin LOGIN --admin LOGIN
python -m app.setup equip CENTRE_FILE
"""

import argparse
import os
import re
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, text

from app.patients.__main__ import add_key
from app.people import first as people
from app.release import RELEASE
from app.setup import accounts
from app.setup.centre import Centre, NotPossible, add_first_place, equip

GRANTS = Path("db/grants")
# Each login, the files with its rights, and where its password comes from.
LOGINS = {
    "di_care_app": (("application.sql",), "APP_DB_PASSWORD"),
    "di_care_usage": (("usage.sql",), "USAGE_DB_PASSWORD"),
    "di_care_jobs": (("application.sql", "jobs.sql"), "JOBS_DB_PASSWORD"),
}
PASSWORD = re.compile(r"[0-9a-f]{32,128}")
# The service runs as this user, and only it may read the keys.
SERVICE = 10001


def prepare(engine: Engine, passwords: dict[str, str]) -> None:
    """Bring the database to this version. It can be repeated, and is, at each start."""
    for name, password in passwords.items():
        if not PASSWORD.fullmatch(password):
            raise NotPossible(f"The password of {name} must be 32 or more hex digits")
    command.upgrade(Config("alembic.ini"), "head")
    with engine.begin() as conn:
        run = conn.exec_driver_sql
        run("SELECT pg_advisory_xact_lock(hashtextextended('prepare', 0))")
        # Only the owner and the two logins below may do anything here.
        run("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        for name, (grants, _) in LOGINS.items():
            row = run(
                """SELECT rolsuper OR rolbypassrls OR rolcreaterole
                   FROM pg_roles WHERE rolname = %s""",
                (name,),
            ).one_or_none()
            if row is None:
                run(f"CREATE ROLE {name} LOGIN")
            elif row[0]:
                raise NotPossible(f"{name} could ignore the access rules")
            # Hexadecimal digits only, so there is nothing to escape.
            run(f"ALTER ROLE {name} PASSWORD '{passwords[name]}'")
            for file in grants:
                script = (GRANTS / file).read_text(encoding="utf-8")
                run(script.replace("{role}", name))


def read_centre(path: Path) -> Centre:
    try:
        return Centre.model_validate_json(path.read_bytes())
    except OSError:
        raise NotPossible(f"{path} cannot be read") from None
    except ValidationError as error:
        lines = [
            f"{'.'.join(map(str, one['loc'])) or 'file'}: {one['msg']}"
            for one in error.errors()
        ]
        raise NotPossible("\n".join(lines)) from None


def sign_in() -> accounts.SignIn:
    return accounts.SignIn(
        httpx.Client(base_url=os.environ["SIGN_IN_URL"], timeout=30),
        os.environ.get("SIGN_IN_REALM", "di-care"),
        os.environ["SIGN_IN_ADMIN"],
        os.environ["SIGN_IN_PASSWORD"],
    )


def first(engine: Engine, centre: Centre, admins: list[str], issuer: str) -> None:
    held = [sign_in().find(login) for login in admins]
    if len(set(held)) < 2:
        raise NotPossible("Name at least two different administrators")
    with engine.begin() as conn:
        operator, site, entity = add_first_place(conn, centre)
        for number, name in held:
            conn.execute(
                text("""INSERT INTO public.principal
                            (operator_id, id, issuer, subject, display_name)
                        VALUES (:operator, gen_random_uuid(), :issuer, :subject, :name)"""),
                dict(operator=operator, issuer=issuer, subject=str(number),
                     name=name or None),
            )  # fmt: skip
        people.name_first_in(
            conn,
            operator,
            site,
            entity,
            issuer,
            [str(number) for number, _ in held],
            90,
        )
        made = equip(conn, centre)
        if path := os.environ.get("DI_CARE_PATIENT_KEYS"):
            keys = Path(path)
            if keys.exists():
                raise NotPossible("There is a key file already. Look at it first")
            add_key(keys, operator, "first", lookup=True)
            if hasattr(os, "chown"):
                os.chown(keys, SERVICE, SERVICE)
    print(f"{centre.site_code} is ready for its {len(held)} administrators.")
    show(made)


def show(made: dict[str, int]) -> None:
    print(
        "Added: " + ", ".join(f"{count} {name}" for name, count in made.items()) + "."
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.setup", description=f"Di-Care {RELEASE}"
    )
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("prepare")
    account = steps.add_parser("account")
    for name in ("login", "first_name", "last_name"):
        account.add_argument(name)
    for name in ("first", "equip"):
        step = steps.add_parser(name)
        step.add_argument("file", type=Path)
        if name == "first":
            step.add_argument("--admin", action="append", default=[], required=True)
    given = parser.parse_args()
    try:
        if given.step == "account":
            new = sign_in().add(given.login, given.first_name, given.last_name)
            print(f"Account ID: {new.id}")
            print(f"First password, to be changed at the sign-in: {new.password}")
            print(f"Second factor, for an authenticator app: {new.secret}")
            print(new.link)
            return
        engine = create_engine(os.environ["DATABASE_URL"])
        if given.step == "prepare":
            prepare(engine, {n: os.environ[env] for n, (_, env) in LOGINS.items()})
            print(f"The database is ready for version {RELEASE}.")
        elif given.step == "first":
            first(engine, read_centre(given.file), given.admin, os.environ["ISSUER"])
        else:
            with engine.begin() as conn:
                made = equip(conn, read_centre(given.file))
            show(made)
    except (NotPossible, accounts.NotPossible, people.NotPossible) as error:
        raise SystemExit(str(error)) from None
    except httpx.HTTPError as error:
        raise SystemExit(f"The sign-in service gave no answer: {error}") from None


if __name__ == "__main__":
    main()
