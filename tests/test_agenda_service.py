from datetime import datetime, timedelta, timezone

import pytest

from services.agenda_service import (
    build_classifier,
    clean_code,
    clean_trigger,
    client_category_chart,
    normalize,
)
from services.google_calendar_service import parse_events

CATEGORIES = [
    {"id": "cat-rec", "code": "REC"},
    {"id": "cat-rei", "code": "REI"},
    {"id": "cat-int", "code": "INT"},
    {"id": "cat-otm", "code": "OTM"},
    {"id": "cat-tre", "code": "TRE"},
]

TRIGGERS = [
    {"client_id": "arte", "trigger": "Arte Que Vende"},
    {"client_id": "sabrina", "trigger": "Dra Sabrina Ribeiro"},
    {"client_id": "sabrina", "trigger": "doutora Sabrina"},
    {"client_id": "sabrina", "trigger": "Sabrina"},
    {"client_id": "ana", "trigger": "Ana"},
    {"client_id": "bruder", "trigger": "Brüder"},
]

classify = build_classifier(CATEGORIES, TRIGGERS)


# ------------------------------------------------------------
# Texto
# ------------------------------------------------------------

def test_normalize_ignores_case_accents_and_extra_spaces():
    assert normalize("  Dr.  José   LUÍS Corrêa ") == "dr. jose luis correa"
    assert normalize(None) == ""


# ------------------------------------------------------------
# Classificação pelo título
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "title, expected",
    [
        # Os exemplos do dia a dia da agência.
        (
            "[REC] Arte Que Vende - Apresentação de resultados",
            ("arte", "cat-rec"),
        ),
        ("[INT] Arte que vende - criar campanha", ("arte", "cat-int")),
        ("[OTM] arte que vende", ("arte", "cat-otm")),
        ("[REC] Mentoria - doutora Sabrina", ("sabrina", "cat-rec")),
        ("[REI] Alinhamento com o Matheus", (None, "cat-rei")),
        ("[TRE] Treinamento de Google Ads", (None, "cat-tre")),
    ],
)
def test_real_world_titles(title, expected):
    assert classify(title) == expected


@pytest.mark.parametrize(
    "title",
    [
        "[rec] Arte Que Vende",
        "[ REC ] Arte Que Vende",
        "Arte Que Vende [REC] resultados",
        "REC - Arte Que Vende",
        "REC: Arte Que Vende",
        "rec arte que vende",
    ],
)
def test_code_is_found_with_or_without_brackets(title):
    assert classify(title) == ("arte", "cat-rec")


@pytest.mark.parametrize(
    "title",
    [
        # O código solto só vale abrindo o título.
        "Arte Que Vende rec",
        # Palavra que só começa com o código não conta.
        "Recado para a Arte Que Vende",
        "Interno Arte Que Vende",
    ],
)
def test_code_inside_other_words_does_not_count(title):
    assert classify(title) == ("arte", None)


def test_client_match_ignores_case_and_accents():
    assert classify("[OTM] BRUDER")[0] == "bruder"
    assert classify("[OTM] brüder - ajuste")[0] == "bruder"


def test_trigger_matches_whole_words_only():
    assert classify("[REC] Ana - resultados")[0] == "ana"
    # "Ana" não pode casar dentro de "Mariana" ou "Anastacia".
    assert classify("[REC] Mariana - resultados")[0] is None
    assert classify("[REC] Anastacia")[0] is None


def test_longest_trigger_wins():
    longer = build_classifier(CATEGORIES, [
        {"client_id": "curto", "trigger": "Arte"},
        {"client_id": "longo", "trigger": "Arte Que Vende"},
    ])

    assert longer("[REC] Arte Que Vende")[0] == "longo"
    assert longer("[REC] Arte e Design")[0] == "curto"


def test_title_without_code_or_client_is_unclassified():
    assert classify("Almoço") == (None, None)
    assert classify("") == (None, None)
    assert classify(None) == (None, None)


def test_inactive_category_is_simply_not_passed():
    without_rec = build_classifier(CATEGORIES[1:], TRIGGERS)

    assert without_rec("[REC] Arte Que Vende") == ("arte", None)


# ------------------------------------------------------------
# Cadastro de tipos e gatilhos
# ------------------------------------------------------------

@pytest.mark.parametrize(
    "value, expected",
    [
        ("rec", "REC"),
        (" [rec] ", "REC"),
        ("ot-m", "OTM"),
        ("", None),
        ("[]", None),
        ("CODIGOGRANDEDEMAIS", None),
        (None, None),
    ],
)
def test_clean_code(value, expected):
    assert clean_code(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("  doutora   Sabrina ", "doutora Sabrina"),
        ("Ana", "Ana"),
        # Curto demais: casaria com quase tudo.
        ("AB", None),
        ("  ", None),
        (None, None),
        ("x" * 81, None),
    ],
)
def test_clean_trigger(value, expected):
    assert clean_trigger(value) == expected


# ------------------------------------------------------------
# Eventos do Google
# ------------------------------------------------------------

def event(**overrides):
    data = {
        "id": "evt-1",
        "status": "confirmed",
        "summary": "[REC] Arte Que Vende",
        "start": {"dateTime": "2026-10-14T09:00:00-03:00"},
        "end": {"dateTime": "2026-10-14T10:30:00-03:00"},
    }
    data.update(overrides)
    return data


def test_timed_event_is_parsed_with_its_duration():
    parsed = parse_events([event(description="pauta")])

    event_id, title, description, starts_at, ends_at = parsed[0]

    assert (event_id, title, description) == (
        "evt-1", "[REC] Arte Que Vende", "pauta"
    )
    assert ends_at - starts_at == timedelta(hours=1, minutes=30)
    assert starts_at.astimezone(timezone.utc) == datetime(
        2026, 10, 14, 12, 0, tzinfo=timezone.utc
    )


def test_utc_timestamps_with_z_are_accepted():
    parsed = parse_events([event(
        start={"dateTime": "2026-10-14T12:00:00Z"},
        end={"dateTime": "2026-10-14T13:00:00Z"},
    )])

    assert parsed[0][3] == datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "ignored",
    [
        # Dia inteiro: não tem hora, então não é tempo de trabalho.
        event(start={"date": "2026-10-14"}, end={"date": "2026-10-15"}),
        event(status="cancelled"),
        # Convite recusado pelo dono da agenda.
        event(attendees=[{"self": True, "responseStatus": "declined"}]),
        # Sem duração.
        event(end={"dateTime": "2026-10-14T09:00:00-03:00"}),
        event(start={"dateTime": "isto não é data"}),
    ],
)
def test_events_that_are_not_working_time_are_ignored(ignored):
    assert parse_events([ignored]) == []


def test_event_declined_by_someone_else_still_counts():
    parsed = parse_events([event(attendees=[
        {"self": True, "responseStatus": "accepted"},
        {"responseStatus": "declined"},
    ])])

    assert len(parsed) == 1


def test_event_without_title_gets_a_placeholder():
    data = event()
    del data["summary"]

    assert parse_events([data])[0][1] == "(sem título)"


# ------------------------------------------------------------
# Gráfico
# ------------------------------------------------------------

def test_chart_keeps_category_colors_stable_and_skips_empty_series():
    panel = {
        "clients": [
            {"name": "Arte", "hours": 5, "by_category": {"REC": 2.0, "OTM": 3.0}},
            {"name": "Sem cliente", "hours": 1, "by_category": {None: 1.0}},
            {"name": "Vazio", "hours": 0, "by_category": {}},
        ],
        "categories": [
            {"code": "OTM"}, {"code": "REC"}, {"code": "INT"}, {"code": None},
        ],
    }

    chart = client_category_chart(panel)

    assert chart["gestores"] == ["Arte", "Sem cliente"]
    # Ordem alfabética fixa: INT=0, OTM=1, REC=2. INT não tem horas e some,
    # mas OTM e REC mantêm as posições (e as cores).
    assert [(s["label"], s["color_slot"], s["data"]) for s in chart["series"]] == [
        ("OTM", 1, [3.0, 0.0]),
        ("REC", 2, [2.0, 0.0]),
        ("Sem tipo", None, [0.0, 1.0]),
    ]
