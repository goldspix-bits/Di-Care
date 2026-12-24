"""Make keys for patient references, and seal stored references with the current one.

python -m app.patients new KEYFILE OPERATOR_ID NAME [--lookup]
python -m app.patients reseal KEYFILE OPERATOR_ID
"""

import argparse
import json
import os
import secrets
from base64 import b64encode
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine, text

from app.patients.keys import PatientKeys, load_keys

_BATCH = 500
_STALE = text("""
    SELECT batch_id, line, payload ->> 'patient_ref' AS stored
    FROM public.import_row
    WHERE operator_id = :operator
      AND NOT starts_with(payload ->> 'patient_ref', :current)
    ORDER BY batch_id, line LIMIT :limit FOR UPDATE
""")
_RESEAL = text("""
    UPDATE public.import_row
    SET payload = jsonb_set(payload, '{patient_ref}', to_jsonb(CAST(:sealed AS text)))
    WHERE (operator_id, batch_id, line) = (:operator, :batch, :line)
""")


def new_key() -> str:
    return b64encode(secrets.token_bytes(32)).decode()


def add_key(path: Path, operator: UUID, name: str, lookup: bool) -> None:
    """Add a key and make it current. Nothing is printed, and no key is removed."""
    data: dict[str, Any] = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {"operators": {}}
    )
    own = data["operators"].setdefault(str(operator), {"keys": {}})
    if name in own["keys"]:
        raise SystemExit("This name is taken. Old keys are never replaced.")
    if lookup:
        if own["keys"]:
            raise SystemExit(
                "A lookup key can only be made with an operator's first key."
            )
        own["lookup"] = new_key()
    own["keys"][name], own["current"] = new_key(), name
    PatientKeys.model_validate(data)
    # Complete before it replaces the old file, and readable by its owner only.
    part = path.with_name(path.name + ".part")
    part.unlink(missing_ok=True)
    with os.fdopen(
        os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    part.replace(path)


def reseal(engine: Engine, keys: PatientKeys, operator: UUID) -> int:
    """Seal every reference of one operator with its current key. It can be repeated."""
    own = keys.operators.get(operator)
    if own is None:
        raise SystemExit("The key file has no keys for this operator.")
    with engine.connect() as conn:
        if not conn.scalar(
            text("""SELECT rolsuper OR rolbypassrls FROM pg_roles
                    WHERE rolname = current_user""")
        ):
            raise SystemExit("Use the database account that maintains the tables.")
    current, done = f"enc:v1:{own.current}:", 0
    while True:
        with engine.begin() as conn:
            rows = conn.execute(
                _STALE, {"operator": operator, "current": current, "limit": _BATCH}
            ).all()
            for row in rows:
                place = (operator, row.batch_id, row.line)
                sealed = keys.seal(*place, keys.open(*place, row.stored))
                conn.execute(
                    _RESEAL,
                    dict(
                        operator=operator,
                        batch=row.batch_id,
                        line=row.line,
                        sealed=sealed,
                    ),
                )
        done += len(rows)
        if len(rows) < _BATCH:
            return done


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.patients")
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("new", help="add a key and make it current")
    old = commands.add_parser("reseal", help="seal stored references with it")
    for command in (new, old):
        command.add_argument("keyfile", type=Path)
        command.add_argument("operator", type=UUID)
    new.add_argument("name")
    new.add_argument("--lookup", action="store_true")
    ask = parser.parse_args()
    if ask.command == "new":
        add_key(ask.keyfile, ask.operator, ask.name, ask.lookup)
        print("Added the key. Restart the service, and keep a copy apart from backups.")
        return
    engine = create_engine(os.environ["DATABASE_URL"])
    count = reseal(engine, load_keys(str(ask.keyfile)), ask.operator)
    print(f"Sealed {count} patient references with the current key.")


if __name__ == "__main__":
    main()
