import pytest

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
