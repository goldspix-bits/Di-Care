from contextlib import ExitStack
from unittest.mock import Mock

import pytest

from tools.release import rehearse
from tools.release.target import RehearsalTarget

GOOD = "sha256:" + "1" * 64
NEXT = "sha256:" + "2" * 64


def test_jobs_can_select_only_their_bound_target() -> None:
    target = RehearsalTarget("di-rehearsal-example", NEXT, GOOD)
    assert target.for_deploy(target.namespace, NEXT) == NEXT
    assert target.for_rollback(target.namespace, GOOD) == GOOD
    for job, allowed, wrong in [
        (target.for_deploy, NEXT, GOOD),
        (target.for_rollback, GOOD, NEXT),
    ]:
        with pytest.raises(ValueError):
            job(target.namespace, wrong)
        with pytest.raises(ValueError):
            job("di-rehearsal-foreign", allowed)


@pytest.mark.parametrize("bad", ["latest", "sha256:abc", NEXT.upper(), NEXT + "\n"])
def test_mutable_or_malformed_image_is_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        RehearsalTarget("di-rehearsal-example", bad, GOOD)


@pytest.mark.parametrize("bad", ["production", "di-rehearsal-", "di-rehearsal-a/b"])
def test_target_is_disposable_only(bad: str) -> None:
    with pytest.raises(ValueError):
        RehearsalTarget(bad, NEXT, GOOD)


@pytest.mark.parametrize("bad", ["", "production"])
def test_rehearsal_validates_before_build(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    build = Mock()
    monkeypatch.setattr(rehearse, "build", build)
    with pytest.raises(ValueError, match="namespace"):
        rehearse.rehearse(bad)
    build.assert_not_called()


def test_created_container_has_exact_cleanup_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docker = Mock(side_effect=RuntimeError("stop at creation"))
    monkeypatch.setattr(rehearse, "docker", docker)
    with ExitStack() as stack, pytest.raises(RuntimeError, match="stop at creation"):
        rehearse.start(stack, "di-rehearsal-example", "north", GOOD)
    args = docker.call_args.args
    assert args[0] == "create"
    assert (
        args[args.index("--label") + 1]
        == "org.di-care.rehearsal.namespace=di-rehearsal-example"
    )


def test_candidate_noop_update_fails_readback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rehearse, "sql", Mock(return_value=b"north=1"))
    with pytest.raises(RuntimeError, match="mutation"):
        rehearse.mutate_and_verify("container", "north=101")
