"""Botão "Detalhar" do Overview: campanhas de cada conta (Meta e Google)."""

import re
from contextlib import nullcontext
from datetime import date
from unittest.mock import patch

import pytest

import app as appmod
import routes.google_ads as google_routes
import services.google_ads_overview_service as google_service
import services.overview_service as meta_service
from services import google_ads_metrics as google
from services import overview_metrics as meta
from services.google_ads_service import GoogleAdsError
from services.meta_oauth_service import MetaOAuthError
from services.overview_service import parse_campaign_rows

CONVERSATION = "onsite_conversion.messaging_conversation_started_7d"
CLIENT = "11111111-1111-1111-1111-111111111111"
FETCH = {"X-Requested-With": "fetch"}


def meta_campaign(name, spend, conversations, impressions=10000, link_clicks=100):
    return {
        "id": name,
        "name": name,
        "objective": "OUTCOME_ENGAGEMENT",
        "totals": {
            "spend": spend,
            "impressions": impressions,
            "clicks": link_clicks,
            "link_clicks": link_clicks,
            "conversations": conversations,
            "reach": impressions // 2,
            "actions": {CONVERSATION: conversations},
            "action_values": {},
        },
    }


def google_campaign(name, cost, conversions, value=0.0):
    return {
        "id": name,
        "name": name,
        "status": "ENABLED",
        "channel": "SEARCH",
        "totals": {
            "cost": cost,
            "impressions": 1000,
            "clicks": 100,
            "conversions": conversions,
            "conversions_value": value,
            "conversion_actions": {"Lead site": conversions},
            "conversion_values": {},
        },
    }


# ------------------------------------------------------------
# Meta
# ------------------------------------------------------------

def test_meta_campaign_rows_keep_the_overview_totals():
    rows = [{
        "campaign_id": "120",
        "campaign_name": "Mensagens | Público frio",
        "objective": "OUTCOME_ENGAGEMENT",
        "spend": "152.37",
        "impressions": "10480",
        "clicks": "310",
        "reach": "6000",
        "actions": [
            {"action_type": CONVERSATION, "value": "12"},
            {"action_type": "link_click", "value": "40"},
        ],
        "action_values": [{"action_type": "omni_purchase", "value": "90"}],
    }, {"campaign_id": "121"}]

    first, second = parse_campaign_rows(rows)

    assert first["totals"] == {
        "spend": 152.37,
        "impressions": 10480,
        "clicks": 310,
        "link_clicks": 40.0,
        "conversations": 12.0,
        "reach": 6000,
        "actions": {CONVERSATION: 12.0, "link_click": 40.0},
        "action_values": {"omni_purchase": 90.0},
    }
    assert second["name"] == "Campanha sem nome"
    assert second["totals"]["spend"] == 0.0


def test_meta_campaigns_are_compared_with_the_account_average():
    detail = meta.build_campaigns(
        "conversations",
        None,
        [meta_campaign("Barata", 100.0, 20), meta_campaign("Cara", 300.0, 10)],
        [],
    )

    cheap, expensive = sorted(detail["campaigns"], key=lambda c: c["spend"])

    # Média da conta: R$ 400 / 30 conversas = R$ 13,33.
    assert cheap["kpi"]["reference"] == pytest.approx(400 / 30)
    assert cheap["kpi"]["has_target"] is False
    assert cheap["kpi"]["status"]["class"] == "healthy"
    # R$ 30 por conversa: mais que o dobro da média.
    assert expensive["kpi"]["status"]["class"] == "critical"


def test_meta_campaigns_use_the_client_target_and_the_table_columns():
    detail = meta.build_campaigns(
        "conversations",
        "12",
        [meta_campaign("A", 100.0, 10), meta_campaign("B", 300.0, 30)],
        [{"key": "frequency"}, {"key": f"action:{CONVERSATION}"}],
    )

    first = detail["campaigns"][0]

    # Quem mais gastou primeiro.
    assert [c["name"] for c in detail["campaigns"]] == ["B", "A"]
    assert first["objective"] == "Engajamento"
    assert first["kpi"]["has_target"] is True
    assert first["kpi"]["reference"] == 12.0
    assert first["extra"]["frequency"]["text"] == "2,00"
    assert first["extra"][f"action:{CONVERSATION}"]["text"] == "30"
    assert detail["average_ctr"] == pytest.approx(1.0)
    assert detail["average_cpm"] == pytest.approx(20.0)


def test_meta_campaign_without_results_is_critical_and_unknown_objective_shows_as_is():
    campaign = meta_campaign("Alcance", 50.0, 0)
    campaign["objective"] = "NEW_OBJECTIVE"

    row = meta.build_campaigns("conversations", None, [campaign], [])["campaigns"][0]

    assert row["kpi"]["status"]["class"] == "critical"
    assert row["objective"] == "NEW_OBJECTIVE"


@pytest.mark.parametrize(
    "keys, valid",
    [
        ([], True),
        (["roas", "action:Lead site"], True),
        (None, False),
        ("roas", False),
        ([1], False),
        ([""], False),
        (["x" * 301], False),
        (["roas"] * 401, False),
    ],
)
def test_requested_columns_are_validated(keys, valid):
    assert (meta.requested_columns(keys) is not None) is valid


# ------------------------------------------------------------
# Google Ads
# ------------------------------------------------------------

def test_google_campaign_rows_join_conversion_actions_and_skip_idle_campaigns():
    rows = [
        {
            "campaign": {
                "id": "1", "name": "Pesquisa | Marca", "status": "ENABLED",
                "advertisingChannelType": "SEARCH",
            },
            "metrics": {
                "costMicros": "152370000", "impressions": "1000", "clicks": "80",
                "conversions": 4.5, "conversionsValue": 900,
            },
        },
        # Não veiculou no período.
        {"campaign": {"id": "2", "name": "Antiga", "status": "PAUSED"}, "metrics": {}},
        # Só conversão (atribuída a um clique de antes).
        {"campaign": {"id": "3", "name": "PMax", "status": "ENABLED"}, "metrics": {}},
    ]
    action_rows = [
        {
            "campaign": {"id": "1"},
            "segments": {"conversionActionName": "Lead site"},
            "metrics": {"allConversions": 3, "allConversionsValue": 0},
        },
        {
            "campaign": {"id": "1"},
            "segments": {"conversionActionName": "Clique WhatsApp"},
            "metrics": {"allConversions": 2.5, "allConversionsValue": 50},
        },
        {
            "campaign": {"id": "3"},
            "segments": {"conversionActionName": "Lead site"},
            "metrics": {"allConversions": 1},
        },
    ]

    campaigns = google.parse_campaign_rows(rows, action_rows)

    assert [c["id"] for c in campaigns] == ["1", "3"]
    assert campaigns[0]["totals"] == {
        "cost": 152.37,
        "impressions": 1000,
        "clicks": 80,
        "conversions": 4.5,
        "conversions_value": 900.0,
        "conversion_actions": {"Lead site": 3.0, "Clique WhatsApp": 2.5},
        "conversion_values": {"Clique WhatsApp": 50.0},
    }
    assert campaigns[0]["channel"] == "SEARCH"


def test_google_campaigns_are_labeled_sorted_and_compared_with_the_account():
    rows = google.build_campaigns(
        "conversations",
        5,
        [google_campaign("Pequena", 100.0, 10), google_campaign("Grande", 500.0, 10)],
        google.list_columns(["Lead site"]),
    )

    big, small = rows

    assert big["name"] == "Grande"
    assert big["status"] == "Ativa"
    assert big["channel"] == "Pesquisa"
    # A meta de conversa é da Meta: vale a média da conta (R$ 30).
    assert big["kpi"]["has_target"] is False
    assert big["kpi"]["reference"] == pytest.approx(30.0)
    assert big["kpi"]["status"]["class"] == "critical"
    assert small["kpi"]["status"]["class"] == "healthy"
    assert big["metrics"]["action:Lead site"]["text"] == "10"


def test_google_roas_target_applies_to_campaigns():
    rows = google.build_campaigns(
        "roas", 3, [google_campaign("Loja", 100.0, 5, value=400.0)], [],
    )

    assert rows[0]["kpi"]["label"] == "ROAS"
    assert rows[0]["kpi"]["has_target"] is True
    assert rows[0]["kpi"]["status"]["class"] == "healthy"


# ------------------------------------------------------------
# Consultas às APIs
# ------------------------------------------------------------

SINCE, UNTIL = date(2026, 10, 1), date(2026, 10, 30)


def test_meta_campaigns_are_one_query_for_the_whole_period():
    account = {
        "id": "act_1", "client_id": CLIENT,
        "kpi_type": "conversations", "kpi_target": None,
    }
    rows = [{"campaign_id": "9", "campaign_name": "Frio", "spend": "10"}]

    with (
        patch.object(meta_service, "get_db_connection", return_value=nullcontext()),
        patch.object(meta_service, "list_overview_accounts", return_value=[account]),
        patch.object(meta_service, "get_access_tokens", return_value={CLIENT: "tk"}),
        patch.object(meta_service, "_insights_request", return_value=rows) as request,
    ):
        detail = meta_service.get_campaigns("act_1", CLIENT, SINCE, UNTIL, [])
        other_client = meta_service.get_campaigns("act_1", "outro", SINCE, UNTIL, [])

    account_id, token, params = request.call_args.args

    assert (account_id, token) == ("act_1", "tk")
    assert params["level"] == "campaign"
    # Um período só: o alcance de cada campanha não soma entre dias.
    assert "time_increment" not in params
    assert "reach" in params["fields"]
    assert params["time_range"] == '{"since":"2026-10-01","until":"2026-10-30"}'
    assert detail["campaigns"][0]["name"] == "Frio"
    # Conta de outro cliente não é consultada.
    assert other_client is None
    assert request.call_count == 1


def test_meta_campaigns_without_token_explain_why():
    account = {"id": "act_1", "client_id": CLIENT, "kpi_type": None, "kpi_target": None}

    with (
        patch.object(meta_service, "get_db_connection", return_value=nullcontext()),
        patch.object(meta_service, "list_overview_accounts", return_value=[account]),
        patch.object(meta_service, "get_access_tokens", return_value={}),
        pytest.raises(MetaOAuthError),
    ):
        meta_service.get_campaigns("act_1", CLIENT, SINCE, UNTIL, [])


def test_google_campaigns_go_through_the_manager_and_survive_missing_actions():
    account = {
        "id": "123", "client_id": CLIENT, "client_name": "Loja",
        "kpi_type": "roas", "kpi_target": None, "login_customer_id": "900",
    }
    calls = []

    def search(customer_id, token, query, login_customer_id):
        calls.append((customer_id, token, login_customer_id, query))

        if "conversion_action_name" in query:
            raise GoogleAdsError("sem permissão nas ações")

        return [{
            "campaign": {"id": "5", "name": "Marca", "status": "ENABLED"},
            "metrics": {"costMicros": "50000000", "impressions": "100"},
        }]

    with (
        patch.object(google_service, "get_db_connection", return_value=nullcontext()),
        patch.object(google_service, "list_google_accounts", return_value=[account]),
        patch.object(google_service, "get_refresh_tokens", return_value={CLIENT: "rt"}),
        patch.object(google_service, "access_token", return_value="at"),
        patch.object(google_service, "search", side_effect=search),
    ):
        campaigns = google_service.get_campaigns("123", CLIENT, SINCE, UNTIL, [])

    assert len(calls) == 2
    assert {call[:3] for call in calls} == {("123", "at", "900")}
    assert all("BETWEEN '2026-10-01' AND '2026-10-30'" in call[3] for call in calls)
    assert all("FROM campaign" in call[3] for call in calls)
    assert [c["name"] for c in campaigns] == ["Marca"]
    assert campaigns[0]["kpi"]["label"] == "ROAS"


def test_google_campaigns_without_connection_explain_why():
    account = {"id": "123", "client_id": CLIENT, "login_customer_id": "123"}

    with (
        patch.object(google_service, "get_db_connection", return_value=nullcontext()),
        patch.object(google_service, "list_google_accounts", return_value=[account]),
        patch.object(google_service, "get_refresh_tokens", return_value={}),
        pytest.raises(GoogleAdsError),
    ):
        google_service.get_campaigns("123", CLIENT, SINCE, UNTIL, [])


# ------------------------------------------------------------
# Rotas
# ------------------------------------------------------------

@pytest.fixture
def client():
    client = appmod.app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = CLIENT

    return client


def payload(**overrides):
    data = {
        "account_id": "act_1",
        "client_id": CLIENT,
        "since": "2026-10-01",
        "until": "2026-10-30",
        "columns": [],
    }
    data.update(overrides)
    return data


def cells(html):
    return len(re.findall(r"<td[\s>]", html))


@pytest.mark.parametrize(
    "url", ["/api/overview/campaigns", "/api/overview/google/campaigns"]
)
def test_detail_needs_the_page_header_and_a_valid_request(client, url):
    assert client.post(url, json=payload()).status_code == 403

    invalid = client.post(url, json=payload(since="2026-11-01"), headers=FETCH)
    assert invalid.status_code == 400

    no_columns = client.post(url, json=payload(columns=None), headers=FETCH)
    assert no_columns.status_code == 400


def test_meta_detail_renders_one_row_per_campaign_with_every_column(client):
    detail = meta.build_campaigns(
        "conversations",
        None,
        [meta_campaign("<b>Frio</b>", 100.0, 10), meta_campaign("Quente", 50.0, 10)],
        [{"key": "roas"}, {"key": "leads"}],
    )

    with patch.object(appmod, "get_overview_campaigns", return_value=detail) as fetch:
        response = client.post(
            "/api/overview/campaigns",
            json=payload(columns=["roas", "leads"]),
            headers=FETCH,
        )

    data = response.get_json()
    html = data["html"]

    assert response.status_code == 200
    assert data["count"] == 2
    assert html.count('class="campaign-row"') == 2
    # 14 colunas fixas da tabela da Meta + as 2 extras pedidas.
    assert cells(html) == 2 * 16
    assert "&lt;b&gt;Frio&lt;/b&gt;" in html
    assert fetch.call_args.args[:2] == ("act_1", CLIENT)


def test_meta_detail_reports_unknown_accounts_and_meta_errors(client):
    with patch.object(appmod, "get_overview_campaigns", return_value=None):
        missing = client.post("/api/overview/campaigns", json=payload(), headers=FETCH)

    with patch.object(
        appmod, "get_overview_campaigns",
        side_effect=MetaOAuthError("Meta recusou a consulta: sem permissão"),
    ):
        refused = client.post("/api/overview/campaigns", json=payload(), headers=FETCH)

    assert missing.status_code == 404
    assert refused.status_code == 502
    assert refused.get_json()["error"] == "Meta recusou a consulta: sem permissão"


def test_google_detail_renders_one_row_per_campaign_with_every_column(client):
    columns = google.list_columns(["Lead site"])
    campaigns = google.build_campaigns(
        "cost_per_lead", None, [google_campaign("Marca", 100.0, 10)], columns,
    )

    with patch.object(google_routes, "get_campaigns", return_value=campaigns):
        response = client.post(
            "/api/overview/google/campaigns",
            json=payload(account_id="123", columns=[c["key"] for c in columns]),
            headers=FETCH,
        )

    data = response.get_json()

    assert data["count"] == 1
    # Seleção, campanha, status, KPI, as métricas e o alerta.
    assert cells(data["html"]) == 5 + len(columns)
    assert "Pesquisa · Ativa" in data["html"]
