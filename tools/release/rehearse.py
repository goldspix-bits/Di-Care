"""Exercise a disposable, offline two-tenant PostgreSQL deployment on local Docker."""

import argparse
import json
import os
import subprocess
import tempfile
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

from tools.release.target import RehearsalTarget, validate_namespace

CONTEXT = Path(__file__).resolve().parents[2] / "deploy" / "rehearsal"
SOCKET = (
    "npipe:////./pipe/docker_engine"
    if os.name == "nt"
    else "unix:///var/run/docker.sock"
)
TENANTS = ("north", "south")


def docker(*args: str, data: bytes | None = None, timeout: int = 90) -> bytes:
    return subprocess.run(
        ["docker", "--host", SOCKET, *args],
        input=data,
        stdout=subprocess.PIPE,
        check=True,
        timeout=timeout,
    ).stdout


def build(readiness: str) -> str:
    with tempfile.TemporaryDirectory() as directory:
        iid = Path(directory) / "image"
        docker(
            "build",
            "--network=none",
            "--iidfile",
            str(iid),
            "--build-arg",
            f"READINESS={readiness}",
            str(CONTEXT),
            timeout=300,
        )
        return iid.read_text().strip()


def sql(container: str, statement: str) -> bytes:
    return docker(
        "exec",
        container,
        "psql",
        "-XAt",
        "-U",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        statement,
    )


def start(stack: ExitStack, namespace: str, tenant: str, image: str) -> str:
    name = f"{namespace}-{tenant}-{uuid.uuid4().hex[:8]}"
    cid = (
        docker(
            "create",
            "--pull=never",
            "--network=none",
            "--label",
            f"org.di-care.rehearsal.namespace={namespace}",
            "--name",
            name,
            "--env",
            "POSTGRES_HOST_AUTH_METHOD=trust",
            image,
        )
        .decode()
        .strip()
    )
    stack.callback(docker, "rm", "-fv", cid)
    docker("start", cid)
    info = json.loads(docker("inspect", cid))[0]
    if info["Image"] != image or set(info["NetworkSettings"]["Networks"]) != {"none"}:
        raise RuntimeError("Running image or network differs from deployment target")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            docker("exec", cid, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
            return cid
        except subprocess.CalledProcessError:
            time.sleep(0.5)
    raise RuntimeError("Database failed its startup probe")


def observe(cid: str) -> str:
    return (
        sql(cid, "select tenant || '=' || units from rehearsal order by tenant")
        .decode()
        .strip()
    )


def ready(cid: str) -> bool:
    return (
        docker("exec", cid, "cat", "/etc/rehearsal-readiness").strip() == b"ready"
        and sql(cid, "select 1").strip() == b"1"
    )


def mutate_and_verify(cid: str, expected_row: str) -> str:
    sql(cid, "update rehearsal set units = units + 100")
    row = observe(cid)
    if row != expected_row:
        raise RuntimeError("Candidate mutation verification failed")
    return row


def rehearse(namespace: str | None = None) -> dict[str, object]:
    ns = "di-rehearsal-" + uuid.uuid4().hex[:16] if namespace is None else namespace
    validate_namespace(ns)
    prior, candidate = build("ready"), build("unready")
    if prior == candidate:
        raise RuntimeError("Builds unexpectedly resolved to the same image")
    target = RehearsalTarget(ns, candidate, prior)
    snapshots: dict[str, bytes] = {}
    expected = {tenant: f"{tenant}={idx}" for idx, tenant in enumerate(TENANTS, 1)}
    with ExitStack() as previous:
        for idx, tenant in enumerate(TENANTS, 1):
            cid = start(previous, ns, tenant, prior)
            sql(
                cid,
                f"create table rehearsal (tenant text primary key, units int); insert into rehearsal values ('{tenant}', {idx})",
            )
            if not ready(cid) or observe(cid) != expected[tenant]:
                raise RuntimeError("Baseline probe failed")
            snapshots[tenant] = docker(
                "exec",
                cid,
                "pg_dump",
                "-Fc",
                "-U",
                "postgres",
                "-t",
                "rehearsal",
                "postgres",
            )

    def restore(stack: ExitStack, image: str) -> list[str]:
        containers = []
        for tenant in TENANTS:
            cid = start(stack, ns, tenant, image)
            docker(
                "exec",
                "-i",
                cid,
                "pg_restore",
                "--exit-on-error",
                "-U",
                "postgres",
                "-d",
                "postgres",
                data=snapshots[tenant],
            )
            if observe(cid) != expected[tenant]:
                raise RuntimeError("Tenant snapshot verification failed")
            containers.append(cid)
        return containers

    with ExitStack() as promotion:
        deployed = restore(promotion, target.for_deploy(ns, candidate))
        candidate_rows = {
            tenant: mutate_and_verify(cid, f"{tenant}={idx + 100}")
            for idx, (tenant, cid) in enumerate(zip(TENANTS, deployed, strict=True), 1)
        }
        probes = [ready(cid) for cid in deployed]
        if any(probes):
            raise RuntimeError("Injected readiness failure was not observed")
    with ExitStack() as recovery:
        restored = restore(recovery, target.for_rollback(ns, prior))
        if not all(ready(cid) for cid in restored):
            raise RuntimeError("Recovery readiness failed")
    return {
        "namespace": ns,
        "candidate": candidate,
        "restored": prior,
        "candidate_ready": probes,
        "candidate_rows": candidate_rows,
        "restored_rows": expected,
        "status": "ROLLED_BACK",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", help="Unique disposable namespace for this run")
    print(json.dumps(rehearse(parser.parse_args().namespace), sort_keys=True))
