from pathlib import Path


def test_contract_bundle_exists() -> None:
    for name in ("openapi", "errors", "events"):
        assert Path(f"contracts/{name}.json").is_file()
