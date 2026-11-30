from decimal import Decimal

from services import task_timer_service as timer


def test_format_duration():
    assert timer.format_duration(0) == "0min"
    assert timer.format_duration(None) == "0min"
    assert timer.format_duration(299) == "4min"
    assert timer.format_duration(3725) == "1h 02min"
    assert timer.format_duration(36000) == "10h 00min"


def test_serialize_running_and_over_estimate():
    fields = timer.serialize({
        "tracked_seconds": 3 * 3600,
        "timer_running_users": "a b",
        "estimated_hours": Decimal("2"),
    })

    assert fields["tracked_label"] == "3h 00min"
    assert fields["tracked_hours"] == 3.0
    assert fields["timer_running_ids"] == ["a", "b"]
    assert fields["tracked_over_estimate"] is True


def test_serialize_without_timer_columns():
    fields = timer.serialize({})

    assert fields["tracked_seconds"] == 0
    assert fields["timer_running_ids"] == []
    assert fields["tracked_over_estimate"] is False


def test_can_track_only_open_tasks():
    assert timer.can_track({"status": "pending"})
    assert timer.can_track({"status": "awaiting_approval"})
    assert not timer.can_track({"status": "completed"})
    assert not timer.can_track({"status": "not_done"})
    assert not timer.can_track({"status": "cancelled"})
