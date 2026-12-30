"""Make keys, and seal stored patient references and files with the current one.

python -m app.patients new KEYFILE OPERATOR_ID NAME [--lookup]
python -m app.patients reseal KEYFILE OPERATOR_ID
python -m app.patients status KEYFILE OPERATOR_ID
"""

import argparse
import hashlib
import json
import os
import secrets
from base64 import b64encode
from pathlib import Path
from typing import Any, NamedTuple
from uuid import UUID

from sqlalchemy import Connection, Engine, create_engine, text

from app.patients.keys import SEALED, PatientKeys, load_keys

_BATCH = 500
_STALE = text("""
    SELECT batch_id, line, payload ->> 'patient_ref' AS stored
    FROM public.import_row
    WHERE operator_id = :operator
      AND (batch_id, line) > (:batch, :line)
      AND NOT starts_with(payload ->> 'patient_ref', :current)
    ORDER BY batch_id, line LIMIT :limit FOR UPDATE
""")
_RESEAL = text("""
    UPDATE public.import_row
    SET payload = jsonb_set(payload, '{patient_ref}', to_jsonb(CAST(:sealed AS text)))
    WHERE (operator_id, batch_id, line) = (:operator, :batch, :line)
""")


_STATUS = text("""
    WITH stored AS (
        SELECT 'reference' AS kind, payload ->> 'patient_ref' AS head
        FROM public.import_row WHERE operator_id = :operator
        UNION ALL
        -- A name of a key has at most 32 letters.
        SELECT 'file', encode(substring(body FROM 1 FOR 48), 'escape')
        FROM public.evidence_file WHERE operator_id = :operator)
    SELECT kind, coalesce(substring(head FROM '^enc:v1:([a-z0-9-]+):'), '')
               AS key_name, count(*) AS n
    FROM stored GROUP BY 1, 2 ORDER BY 1, 2
""")
_STALE_FILE = text("""
    SELECT id, site_id, entity_key, fingerprint, body FROM public.evidence_file
    WHERE operator_id = :operator
      AND (id, site_id, entity_key) > (:id, :site, :entity)
      AND substring(body FROM 1 FOR length(:current)) <> :current
    ORDER BY id, site_id, entity_key LIMIT 1 FOR UPDATE
""")
_RESEAL_FILE = text("""
    UPDATE public.evidence_file SET body = :body
    WHERE (operator_id, site_id, entity_key, id) = (:operator, :site, :entity, :id)
""")
_MOVED = text("""
    INSERT INTO public.key_change (operator_id, key_name, kind, sealed)
    VALUES (:operator, :key, :kind, :sealed)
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


def _maintain(engine: Engine) -> None:
    with engine.connect() as conn:
        if not conn.scalar(
            text("""SELECT rolsuper OR rolbypassrls FROM pg_roles
                    WHERE rolname = current_user""")
        ):
            raise SystemExit("Use the database account that maintains the tables.")


def status(engine: Engine, operator: UUID) -> dict[tuple[str, str], int]:
    """How many references and files each key sealed. Without a seal, no name."""
    _maintain(engine)
    with engine.connect() as conn:
        rows = conn.execute(_STATUS, {"operator": operator}).all()
    return {(row.kind, row.key_name): row.n for row in rows}


class Resealed(NamedTuple):
    references: int
    files: int


def reseal(engine: Engine, keys: PatientKeys, operator: UUID) -> Resealed:
    """Seal every reference and file of one operator with its current key.

    Each batch is complete or not there, so this can stop at any time and be repeated.
    """
    own = keys.operators.get(operator)
    if own is None:
        raise SystemExit("The key file has no keys for this operator.")
    _maintain(engine)
    current = f"{SEALED}{own.current}:"

    def moved(conn: Connection, kind: str, count: int) -> None:
        if count:
            conn.execute(
                _MOVED,
                dict(operator=operator, key=own.current, kind=kind, sealed=count),
            )

    references = files = 0
    # Each batch goes on after the last one. What was stored meanwhile with the older
    # key can lie before it, so the last pass is one that finds nothing.
    place, found = (UUID(int=0), 0), 0
    while True:
        with engine.begin() as conn:
            rows = conn.execute(
                _STALE,
                dict(
                    operator=operator,
                    current=current,
                    limit=_BATCH,
                    batch=place[0],
                    line=place[1],
                ),
            ).all()
            for row in rows:
                place = (row.batch_id, row.line)
                stored = keys.open(operator, *place, row.stored)
                conn.execute(
                    _RESEAL,
                    dict(
                        operator=operator,
                        batch=row.batch_id,
                        line=row.line,
                        sealed=keys.seal(operator, *place, stored),
                    ),
                )
            moved(conn, "reference", len(rows))
        references += len(rows)
        found += len(rows)
        if not rows:
            if not found:
                break
            place, found = (UUID(int=0), 0), 0
    # Another site or entity can have a file with the same number.
    start = dict(id=UUID(int=0), site=UUID(int=0), entity="")
    after = start
    while True:
        with engine.begin() as conn:
            old = conn.execute(
                _STALE_FILE,
                dict(operator=operator, current=current.encode(), **after),
            ).one_or_none()
            if old is not None:
                place_of = dict(id=old.id, site=old.site_id, entity=old.entity_key)
                content = keys.open_file(operator, old.id, bytes(old.body))
                plain = hashlib.sha256(content).hexdigest()
                # Kept before the operator had a lookup key, or since.
                if old.fingerprint not in (plain, keys.mark(operator, plain)):
                    raise SystemExit(
                        f"File {old.id} is not what was kept. It was not changed."
                    )
                changed = conn.execute(
                    _RESEAL_FILE,
                    dict(
                        operator=operator,
                        body=keys.seal_file(operator, old.id, content),
                        **place_of,
                    ),
                )
                if changed.rowcount != 1:
                    raise SystemExit(f"File {old.id} was not changed.")
                moved(conn, "file", 1)
        if old is not None:
            files, after = files + 1, place_of
        elif after != start:
            after = start
        else:
            return Resealed(references, files)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.patients")
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("new", help="add a key and make it current")
    old = commands.add_parser("reseal", help="seal stored references with it")
    count = commands.add_parser("status", help="count what each key sealed")
    for command in (new, old, count):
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
    ring = load_keys(str(ask.keyfile))
    if ask.command == "reseal":
        done = reseal(engine, ring, ask.operator)
        print(
            f"Sealed {done.references} patient references and {done.files} files"
            " with the current key."
        )
    own = ring.operators.get(ask.operator)
    for (kind, name), number in status(engine, ask.operator).items():
        if not name:
            print(f"{kind}: {number} (NOT SEALED)")
            continue
        known = own is not None and name in own.keys
        missing = "" if known else " (THIS KEY IS MISSING)"
        print(f"{kind}, key {name}: {number}{missing}")


if __name__ == "__main__":
    main()
