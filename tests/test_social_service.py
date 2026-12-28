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
    static = {"status": "plan_approved", "format": "static"}
    video = {"status": "plan_approved", "format": "video"}
    assert ss.next_status(static) == "design"
    assert ss.next_status(video) == "recording"
    assert ss.previous_status({"status": "design", "format": "carousel"}) == "plan_approved"


def test_plan_stages_come_after_script():
    assert ss.next_status({"status": "script", "format": "static"}) == "plan_client"
    assert ss.next_status({"status": "plan_client", "format": "static"}) == "plan_approved"
    assert ss.AUTO_APPROVE_TARGET["plan_client"] == "plan_approved"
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


def test_routine_develop_day_is_a_business_day_of_the_previous_month():
    # 1º dia útil de janeiro de 2027: dia 1 é feriado, 2 e 3 fim de semana.
    assert sp.routine_develop_on(date(2027, 2, 1), 1) == date(2027, 1, 4)
    assert sp.routine_develop_on(date(2027, 2, 1), 8) == date(2027, 1, 13)
    # Mais dias úteis do que o mês tem: o último dia do mês.
    assert sp.routine_develop_on(date(2027, 3, 1), 30) == date(2027, 2, 28)


def test_default_develop_on_without_client_day_is_first_friday():
    assert sp.default_develop_on(date(2027, 1, 1)) == date(2026, 12, 4)
    assert sp.default_develop_on(date(2027, 1, 1), 3) == date(2026, 12, 3)


def test_routine_competences_open_ten_business_days_before_the_due():
    # 1º dia útil de janeiro (04/01): aparece 10 dias úteis antes (17/12).
    assert sp.routine_competences(date(2026, 12, 16), 1) == []
    assert sp.routine_competences(date(2026, 12, 17), 1) == [date(2027, 2, 1)]
    assert sp.routine_competences(date(2027, 1, 4), 1) == [date(2027, 2, 1)]
    # Prazo que já passou não é criado sozinho.
    assert sp.routine_competences(date(2027, 1, 5), 1) == []


def test_parse_develop_day():
    assert sp.parse_develop_day("") == (None, None)
    assert sp.parse_develop_day(" 5 ") == (5, None)
    assert sp.parse_develop_day("0")[1]
    assert sp.parse_develop_day("21")[1]
    assert sp.parse_develop_day("x")[1]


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
    assert "só vai para Ajustes" in move(post(), "published", ANA, "admin")[1]
    error = move(post(), "adjustments", ANA, "social_media")[1]
    assert "o que o cliente pediu" in error
    assert "só para vídeo" in move(
        post(status="script"), "recording", ANA, "social_media"
    )[1]
    assert "Só Bia" in move(
        post(status="internal_review"), "client", ANA, "coordenador"
    )[1]
    assert "Só peças na Revisão interna (reprovadas) ou com o cliente" in move(
        post(status="design"), "adjustments", ANA, "social_media", comment="x"
    )[1]


def test_who_decides_the_internal_review():
    assert ss.can_decide_review(post(), BIA, "designer")
    assert not ss.can_decide_review(post(), ANA, "coordenador")
    # Administrador decide sempre, mesmo com outro aprovador na peça.
    assert ss.can_decide_review(post(), ANA, "admin")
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


# ------------------------------------------------------------
# Cronogramas: dias úteis, aprovação automática, progresso, etapas
# ------------------------------------------------------------


def test_easter_and_holidays():
    assert ss.easter(2026) == date(2026, 4, 5)
    assert ss.easter(2027) == date(2027, 3, 28)
    days = ss.holidays(2027)
    assert date(2027, 2, 8) in days and date(2027, 2, 9) in days  # Carnaval
    assert date(2027, 3, 26) in days  # Sexta-feira Santa
    assert date(2027, 5, 27) in days  # Corpus Christi
    assert date(2027, 12, 25) in days
    assert not ss.is_business_day(date(2026, 12, 19))  # sábado
    assert ss.is_business_day(date(2026, 12, 18))


def test_business_days_skip_weekends_and_holidays():
    friday = datetime(2026, 12, 18, 15, 0, tzinfo=APP_TZ)
    # Sexta 15h + 2 dias úteis = terça 15h.
    tuesday = datetime(2026, 12, 22, 15, 0, tzinfo=APP_TZ)
    assert ss.add_business_days(friday, 2) == tuesday
    # Quarta 23/12 + 2: quinta 24, (25 é Natal), segunda 28.
    wednesday = datetime(2026, 12, 23, 10, 0, tzinfo=APP_TZ)
    monday = datetime(2026, 12, 28, 10, 0, tzinfo=APP_TZ)
    assert ss.add_business_days(wednesday, 2) == monday
    # Enviado no sábado: conta a partir de segunda.
    saturday = datetime(2026, 12, 19, 9, 0, tzinfo=APP_TZ)
    next_monday = datetime(2026, 12, 21, 9, 0, tzinfo=APP_TZ)
    assert ss.add_business_days(saturday, 1) == next_monday
    assert ss.approval_deadline(None, 2) is None


def milestone_post(**overrides):
    data = {
        "status": "pauta",
        "file_url": None,
        "caption_ready": False,
        "scheduled": False,
    }
    data.update(overrides)
    return data


def test_one_published_post_of_eight_is_12_5_percent():
    posts = [milestone_post(status="published")] + [milestone_post()] * 7
    progress = ss.progress_from_posts(posts)
    assert progress["percent"] == 12.5
    assert [m["done"] for m in progress["milestones"]] == [1, 1, 1, 1, 1]


def test_each_milestone_is_a_fifth_split_by_posts():
    # Arte anexada conta mesmo em ajuste; legenda conta pela caixinha.
    posts = [
        milestone_post(status="adjustments", cover_link="https://x/a.png"),
        milestone_post(caption_ready=True),
        milestone_post(),
        milestone_post(),
    ]
    progress = ss.progress_from_posts(posts)
    # arte 1/4, legenda 1/4, enviado 1/4 (em ajuste já foi enviado).
    assert progress["percent"] == 15.0
    assert ss.progress_from_counts(0, {})["percent"] == 0
    marks = ss.post_milestones(milestone_post(status="approved", scheduled=True))
    assert marks == {
        "art": False,
        "caption": False,
        "sent": True,
        "scheduled": True,
        "published": False,
    }


def test_art_needs_the_final_file_not_the_folder():
    folder = "https://drive.google.com/drive/folders/x"
    assert not ss.post_milestones(milestone_post(format="static", file_url=folder))["art"]
    assert ss.post_milestones(milestone_post(format="static", cover_link="https://x/a.png"))["art"]
    assert not ss.post_milestones(milestone_post(format="video", cover_link="https://x/a.png"))["art"]
    assert ss.post_milestones(milestone_post(format="video", video_url="https://x/v.mp4"))["art"]
    assert ss.post_milestones(milestone_post(status="published"))["art"]


def test_cover_url_only_for_images():
    image = "https://cdn.x.com/a/capa.JPG?w=200"
    assert ss.cover_url(image) == image
    assert ss.cover_url("https://drive.google.com/file/d/123/view") is None
    assert ss.cover_url(None) is None


def test_calendar_arrow_and_lateness():
    assert ss.next_calendar_status("to_develop") == "developing"
    assert ss.next_calendar_status("internal_review") == "client"
    assert ss.next_calendar_status("client") == "approved"
    assert ss.next_calendar_status("adjusting") == "client"
    assert ss.next_calendar_status("approved") is None

    today = date(2026, 12, 18)
    january = date(2027, 1, 1)
    assert ss.calendar_is_late("developing", january, date(2026, 12, 10), today)
    assert not ss.calendar_is_late("client", january, date(2026, 12, 10), today)
    assert ss.calendar_is_late("client", date(2026, 12, 1), None, today)
    assert not ss.calendar_is_late("approved", date(2026, 12, 1), None, today)


def calendar(**overrides):
    data = {"id": "c1", "status": "to_develop", "owner_id": ANA}
    data.update(overrides)
    return data


def test_calendar_move_rules():
    check = ss.check_calendar_move
    no_permission = check(calendar(), "developing", ANA, "user", None, None)
    assert no_permission.startswith("Você não")
    assert "responsável" in check(
        calendar(owner_id=None), "developing", ANA, "social_media", None, None
    )
    assert check(calendar(), "developing", ANA, "social_media", None, None) is None
    assert "Em ajuste" in check(
        calendar(status="client"), "developing", ANA, "social_media", None, None
    )
    assert "o que o cliente pediu" in check(
        calendar(status="client"), "adjusting", ANA, "social_media", None, None
    )
    assert "Só cronogramas" in check(
        calendar(status="developing"), "adjusting", ANA, "social_media", "x", None
    )
    # Aprovação interna: só o aprovador padrão ou admin/coordenador/supervisor.
    review = calendar(status="internal_review")
    assert "supervisor" in check(review, "client", ANA, "social_media", None, BIA)
    assert check(review, "client", BIA, "social_media", None, BIA) is None
    assert check(review, "client", ANA, "admin", None, BIA) is None
    # Devolver não precisa de aprovador.
    assert check(review, "developing", ANA, "social_media", None, BIA) is None


def test_post_arrow_goes_to_approval_when_with_client():
    assert ss.arrow_status({"status": "client", "format": "static"}) == "approved"
    assert ss.arrow_status({"status": "adjustments", "format": "static"}) == "client"
    assert ss.arrow_status({"status": "plan_approved", "format": "static"}) == "design"


def test_post_form_reads_ready_checkboxes():
    form = MultiDict([
        ("format", "static"), ("post_at", "2027-01-05T18:00"),
        ("caption_ready", "1"),
    ])
    data, error = ss.parse_post_form(form, set())
    assert error is None
    assert data["caption_ready"] is True and data["scheduled"] is False


def test_calendar_form():
    form = MultiDict([("owner_id", ANA), ("develop_on", "2026-12-04")])
    data, error = ss.parse_calendar_form(form, {ANA})
    assert error is None
    assert data["develop_on"] == date(2026, 12, 4) and data["owner_id"] == ANA
    other = MultiDict([("owner_id", BIA)])
    assert ss.parse_calendar_form(other, {ANA})[1] == "Pessoa inválida."
    bad_day = MultiDict([("develop_on", "x")])
    assert "inválida" in ss.parse_calendar_form(bad_day, {ANA})[1]


def test_transfer_only_to_a_calendar_of_the_same_client(monkeypatch):
    post = {
        "id": "p1",
        "client_id": "c1",
        "calendar_id": "dez",
        "competence": date(2026, 12, 1),
        "post_at": datetime(2026, 12, 9, 12, 0, tzinfo=APP_TZ),
    }
    calendars = {
        "jan": {"id": "jan", "client_id": "c1", "competence": date(2027, 1, 1)},
        "dez": {"id": "dez", "client_id": "c1", "competence": date(2026, 12, 1)},
        "outro": {"id": "outro", "client_id": "c2", "competence": date(2027, 1, 1)},
    }
    monkeypatch.setattr(ss, "get_calendar", lambda cid: calendars.get(cid))
    moved = []
    monkeypatch.setattr(
        ss,
        "reschedule_post",
        lambda p, day, actor, transfer_to=None: moved.append((day, transfer_to["id"])) or day,
    )

    assert ss.transfer_post(post, "outro", date(2027, 1, 20), "u")[1]
    assert ss.transfer_post(post, "dez", date(2026, 12, 20), "u")[1]
    assert ss.transfer_post(post, "jan", None, "u")[1]
    assert "janeiro" in ss.transfer_post(post, "jan", date(2027, 2, 1), "u")[1]
    assert not moved

    assert ss.transfer_post(post, "jan", date(2027, 1, 20), "u") == (date(2027, 1, 20), None)
    assert moved == [(date(2027, 1, 20), "jan")]


def test_post_form_reads_the_creative_number():
    base = {"format": "static", "post_at": "2027-01-04T12:05"}
    data, error = ss.parse_post_form(MultiDict({**base, "number": "7"}), set())
    assert error is None and data["number"] == 7
    data, error = ss.parse_post_form(MultiDict(base), set())
    assert error is None and "number" not in data
    assert ss.parse_post_form(MultiDict({**base, "number": "0"}), set())[1]
    assert ss.parse_post_form(MultiDict({**base, "number": "x"}), set())[1]
