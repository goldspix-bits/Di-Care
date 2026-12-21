import subprocess
from pathlib import Path


def test_authenticated_csv_client() -> None:
    root = Path(__file__).resolve().parents[3]
    subprocess.run(
        [
            "npm.cmd" if __import__("os").name == "nt" else "npm",
            "run",
            "build",
            "--prefix",
            "web",
        ],
        cwd=root,
        check=True,
    )
    subprocess.run(
        ["node", "--test", "tests/components/shell/test_client.mjs"],
        cwd=root,
        check=True,
    )
