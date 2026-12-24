from datetime import UTC, datetime, timedelta

from app.assist.camera.service import gaps

START = datetime(2026, 12, 24, tzinfo=UTC)
HOUR = timedelta(hours=1)


def test_each_hour_without_a_picture_is_a_gap() -> None:
    taken = [START, START + timedelta(minutes=59), START + 3 * HOUR]
    found = gaps(taken, START, START + 4 * HOUR, HOUR)
    assert found == (START + HOUR, START + 2 * HOUR)


def test_a_time_that_is_not_over_is_no_gap() -> None:
    assert gaps([], START, START + timedelta(minutes=59), HOUR) == ()
