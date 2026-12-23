"""Run the device drill from the checkout, on a disposable PostgreSQL."""

import re
import secrets
import subprocess
import time
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

from tests.components.hold.verify_device import verify

ROOT = Path(__file__).resolve().parents[3]


def docker(*args: str) -> str:
    return subprocess.run(
        ("docker", *args), check=True, text=True, stdout=subprocess.PIPE
    ).stdout.strip()


def main() -> None:
    # The same pinned image as the stack.
    found = re.search(
        r"image: (postgres:\S+)", (ROOT / "compose.yaml").read_text(encoding="utf-8")
    )
    assert found
    name, password = "di-care-device-" + secrets.token_hex(6), secrets.token_hex(24)
    docker(
        "run", "--detach", "--rm", "--name", name, "--publish", "127.0.0.1::5432",
        "--env", "POSTGRES_DB=di_care", "--env", f"POSTGRES_PASSWORD={password}",
        found[1],
    )  # fmt: skip
    try:
        port = docker("port", name, "5432/tcp").splitlines()[0].rsplit(":", 1)[1]
        url = URL.create(
            "postgresql+psycopg",
            "postgres",
            password,
            "127.0.0.1",
            int(port),
            "di_care",
        )
        engine = create_engine(url)
        deadline = time.monotonic() + 60
        while True:
            try:
                engine.connect().close()
                break
            except OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)
        engine.dispose()
        verify(url)
    finally:
        docker("stop", "--time", "2", name)


if __name__ == "__main__":
    main()
