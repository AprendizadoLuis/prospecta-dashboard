"""Módulo Social media: regras sem banco (datas, códigos, distribuição)."""

from datetime import date, datetime, time, timedelta

from werkzeug.datastructures import MultiDict

from services import social_planning as sp
from services import social_service as ss
from services.task_service import APP_TZ

ANA = "a0000000-0000-0000-0000-000000000001"
BIA = "b0000000-0000-0000-0000-000000000002"


def test_post_code_and_competence():
    assert ss.post_code(3, date(2026, 12, 1)) == "CRIATIVO 3 DEZ/26"
    assert ss.competence_label(date(2027, 1, 1)) == "JAN/27"
    assert ss.parse_competence("2026-12") == date(2026, 12, 1)
    assert ss.parse_competence("dezembro") is None
    # 23h de 31/12 em São Paulo ainda é dezembro (em UTC já seria janeiro).
    late = datetime(2026, 12, 31, 23, 0, tzinfo=APP_TZ)
    assert ss.competence_of(late) == date(2026, 12, 1)


def test_period_shortcuts_come_from_the_date():
    today = date(2026, 11, 30)
    assert ss.period_range("current", today) == (date(2026, 11, 1), date(2026, 11, 30))
    assert ss.period_range("next", today) == (date(2026, 12, 1), date(2026, 12, 31))
    assert ss.period_range("plus2", today) == (date(2027, 1, 1), date(2027, 1, 31))
    assert ss.period_range("overdue", today) == (None, None)


def test_weeks_of_the_month_start_on_monday():
    weeks = ss.week_ranges(date(2027, 1, 1))  # sexta
    assert weeks[0] == (1, date(2027, 1, 1), date(2027, 1, 3))
    assert weeks[1] == (2, date(2027, 1, 4), date(2027, 1, 10))
    assert weeks[-1][2] == date(2027, 1, 31)
    assert ss.week_of(date(2027, 1, 5)) == 2


def test_recording_is_skipped_for_non_video():
    static = {"status": "script", "format": "static"}
    video = {"status": "script", "format": "video"}
    assert ss.next_status(static) == "design"
    assert ss.next_status(video) == "recording"
    assert ss.previous_status({"status": "design", "format": "carousel"}) == "script"
    assert ss.next_status({"status": "published", "format": "video"}) is None


def test_formats_are_interleaved():
    assert sp.format_sequence({"video": 4, "static": 4}) == ["static", "video"] * 4
    sequence = sp.format_sequence({"video": 2, "static": 4})
    assert sorted(sequence) == ["static"] * 4 + ["video"] * 2
    assert sequence[0] == "static" and "video" in sequence[:3]


def test_slots_spread_over_the_chosen_weekdays():
    slots = sp.plan_slots(date(2026, 12, 1), [2, 4], time(18, 0), 8)
    days = [slot.date() for slot in slots]
    assert len(days) == 8 and len(set(days)) == 8
    assert all(day.isoweekday() in (2, 4) for day in days)
    assert all(slot.hour == 18 and slot.tzinfo is not None for slot in slots)
    # Mais peças do que dias: repete dias, sem perder nenhuma.
    assert len(sp.plan_slots(date(2026, 12, 1), [1], time(9, 0), 7)) == 7


def test_playbook_dues_are_fridays_of_the_previous_month():
    dues = sp.playbook_dues(date(2027, 1, 1))
    assert dues == {
        "planning": date(2026, 12, 4),
        "captions": date(2026, 12, 11),
        "approval": date(2026, 12, 18),
        "scheduling": date(2026, 12, 25),
        "checkin": date(2027, 1, 1),
    }


def test_late_due_moves_to_the_next_6pm():
    now = datetime(2026, 11, 30, 19, 0, tzinfo=APP_TZ)
    assert sp._due_at(date(2026, 11, 6), now) == datetime(
        2026, 12, 1, 18, 0, tzinfo=APP_TZ
    )
    assert sp._due_at(date(2026, 12, 4), now) == datetime(
        2026, 12, 4, 18, 0, tzinfo=APP_TZ
    )


def test_same_weekday_position_when_duplicating():
    # 2ª terça de dez/26 (08/12) -> 2ª terça de jan/27 (12/01).
    assert sp._same_weekday_position(date(2026, 12, 8), date(2027, 1, 1)) == date(
        2027, 1, 12
    )
    # 5ª terça (29/12) não existe em fev/27: vira a última.
    assert sp._same_weekday_position(date(2026, 12, 29), date(2027, 2, 1)) == date(
        2027, 2, 23
    )


def test_days_with_client_sums_each_round():
    start = datetime(2026, 12, 1, 9, 0, tzinfo=APP_TZ)
    events = [
        {"kind": "sent_to_client", "created_at": start},
        {"kind": "client_requested_changes", "created_at": start + timedelta(days=2)},
        {"kind": "changes_sent", "created_at": start + timedelta(days=3)},
        {"kind": "client_approved", "created_at": start + timedelta(days=4)},
    ]
    assert ss.days_with_client(events) == 3.0
    open_round = events[:3]
    assert ss.days_with_client(open_round, now=start + timedelta(days=5)) == 4.0


def post(**overrides):
    data = {
        "id": "p1",
        "status": "client",
        "format": "static",
        "approver_id": BIA,
        "approver_name": "Bia",
        "calendar_approved": True,
    }
    data.update(overrides)
    return data


def test_move_rules_that_need_no_database():
    move = ss.move_post
    assert move(post(), "approved", ANA, "user")[1].startswith("Você não tem")
    assert "só vai para Ajustes" in move(post(), "design", ANA, "social_media")[1]
    error = move(post(), "adjustments", ANA, "social_media")[1]
    assert "o que o cliente pediu" in error
    assert "só para vídeo" in move(
        post(status="script"), "recording", ANA, "social_media"
    )[1]
    assert "Só Bia" in move(
        post(status="internal_review"), "client", ANA, "admin"
    )[1]
    assert "Só peças que estão com o cliente" in move(
        post(status="design"), "adjustments", ANA, "social_media", comment="x"
    )[1]


def test_who_decides_the_internal_review():
    assert ss.can_decide_review(post(), BIA, "designer")
    assert not ss.can_decide_review(post(), ANA, "admin")
    no_approver = post(approver_id=None)
    assert ss.can_decide_review(no_approver, ANA, "coordenador")
    assert not ss.can_decide_review(no_approver, ANA, "social_media")


def test_generate_form():
    form = MultiDict([
        ("competence", "2027-01"), ("count_video", "4"), ("count_static", "4"),
        ("count_carousel", "0"), ("count_stories", "0"), ("weekdays", "2"),
        ("weekdays", "4"), ("post_time", "18:30"), ("owner_id", ANA),
        ("create_tasks", "0"), ("create_tasks", "1"),
    ])
    params, error = sp.parse_generate_form(form, {ANA})
    assert error is None
    assert params["competence"] == date(2027, 1, 1)
    assert params["weekdays"] == [2, 4]
    assert params["post_time"] == time(18, 30)
    assert params["create_tasks"] is True

    form.setlist("create_tasks", ["0"])
    assert sp.parse_generate_form(form, {ANA})[0]["create_tasks"] is False

    form.setlist("weekdays", [])
    assert "dia de postagem" in sp.parse_generate_form(form, {ANA})[1]

    form.setlist("weekdays", ["2"])
    form["owner_id"] = BIA
    assert sp.parse_generate_form(form, {ANA})[1] == "Pessoa inválida."
