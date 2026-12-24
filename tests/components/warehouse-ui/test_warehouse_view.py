import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_warehouse_view() -> None:
    files = sorted(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "web/src/warehouse").glob("*.test.ts")
    )
    assert files
    subprocess.run(["node", "tools/ci/web-test.mjs", *files], cwd=ROOT, check=True)
