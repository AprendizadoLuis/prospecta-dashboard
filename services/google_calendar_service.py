"""
Conexão com o Google Agenda de cada gestor (somente leitura).

Fluxo:
  1. O usuário autoriza o acesso (OAuth) e o Google devolve um token de
     longa duração, que fica criptografado em user_google_connections.
  2. A sincronização lê os eventos da agenda principal e os copia para
     calendar_events, já classificados por cliente e por tipo de tarefa
     (services/agenda_service.py).

Configuração (variáveis de ambiente; na máquina local também vale o
arquivo credentials/google_client_secret.json):
    GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import requests
from cryptography.fernet import Fernet, InvalidToken
from psycopg.rows import dict_row

from services.auth_service import get_db_connection
from services.task_service import APP_TZ

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
EVENTS_URL = (
    "https://www.googleapis.com/calendar/v3/calendars/primary/events"
)

# Somente leitura da agenda, mais o e-mail para mostrar qual conta
# está conectada.
SCOPES = "openid email https://www.googleapis.com/auth/calendar.readonly"

# A cada sincronização, os eventos desta janela são relidos. O que é
# mais antigo fica guardado como histórico.
SYNC_PAST_DAYS = 60
SYNC_FUTURE_DAYS = 30

# Na primeira sincronização busca-se mais para trás.
FIRST_SYNC_PAST_DAYS = 365

# Depois desse tempo a tela pede uma atualização em segundo plano.
STALE_AFTER_MINUTES = 60

MIN_SYNC_INTERVAL_MINUTES = 5

TIMEOUT_SECONDS = 20

_SECRET_FILE = (
    Path(__file__).resolve().parent.parent
    / "credentials"
    / "google_client_secret.json"
)


class GoogleCalendarError(Exception):
    pass


# ============================================================
# CONFIGURAÇÃO
# ============================================================

def _config():
    config = {
        "client_id": os.getenv("GOOGLE_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
        "redirect_uri": os.getenv("GOOGLE_REDIRECT_URI"),
    }

    # Na máquina local, o arquivo baixado do Google Cloud completa o
    # que não estiver nas variáveis de ambiente.
    if not all(config.values()) and _SECRET_FILE.exists():
        try:
            data = json.loads(_SECRET_FILE.read_text(encoding="utf-8"))
            web = data.get("web") or data.get("installed") or {}
        except (OSError, ValueError):
            web = {}

        config["client_id"] = config["client_id"] or web.get("client_id")
        config["client_secret"] = (
            config["client_secret"] or web.get("client_secret")
        )
        config["redirect_uri"] = config["redirect_uri"] or next(
            iter(web.get("redirect_uris") or []), None
        )

    if not all(config.values()):
        raise GoogleCalendarError(
            "A conexão com o Google Agenda ainda não foi configurada "
            "no servidor."
        )

    return config


def is_configured():
    try:
        _config()
    except GoogleCalendarError:
        return False

    return True


def callback_host():
    """Endereço para onde o Google devolve o usuário (ou None)."""
    try:
        return urlsplit(_config()["redirect_uri"]).netloc
    except GoogleCalendarError:
        return None


def _fernet():
    # A mesma chave que já protege os tokens da Meta.
    key = os.getenv("META_TOKEN_ENCRYPTION_KEY")

    if not key:
        raise GoogleCalendarError(
            "A chave de criptografia dos tokens não está configurada."
        )

    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise GoogleCalendarError(
            "A chave de criptografia dos tokens é inválida."
        ) from exc


# ============================================================
# OAUTH
# ============================================================

def build_authorization_url(state):
    config = _config()

    return AUTH_URL + "?" + urlencode({
        "client_id": config["client_id"],
        "redirect_uri": config["redirect_uri"],
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
        # offline + consent garantem o token de longa duração.
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    })


# Login com Google: só identifica a pessoa (e-mail). Não pede acesso à
# agenda nem guarda token nenhum.
LOGIN_SCOPES = "openid email"


def build_login_url(state):
    config = _config()

    return AUTH_URL + "?" + urlencode({
        "client_id": config["client_id"],
        "redirect_uri": config["redirect_uri"],
        "response_type": "code",
        "scope": LOGIN_SCOPES,
        "state": state,
        "prompt": "select_account",
    })


def exchange_login_code(code):
    """E-mail (já verificado pelo Google) de quem acabou de autorizar."""
    status, data = _token_request({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": _config()["redirect_uri"],
    })

    if status != 200 or not data.get("access_token"):
        raise GoogleCalendarError(
            "Não foi possível concluir o login com o Google."
        )

    try:
        info = requests.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {data['access_token']}"},
            timeout=TIMEOUT_SECONDS,
        )
        profile = info.json() if info.ok else {}
    except (requests.RequestException, ValueError) as exc:
        raise GoogleCalendarError(
            "Não foi possível comunicar com o Google."
        ) from exc

    # Sem a confirmação do Google de que o e-mail pertence à pessoa,
    # o login não é aceito.
    if not profile.get("email") or not profile.get("email_verified"):
        raise GoogleCalendarError(
            "O Google não confirmou o e-mail desta conta."
        )

    return profile["email"]


def _token_request(payload):
    config = _config()

    try:
        response = requests.post(
            TOKEN_URL,
            data={
                "client_id": config["client_id"],
                "client_secret": config["client_secret"],
                **payload,
            },
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        raise GoogleCalendarError(
            "Não foi possível comunicar com o Google."
        ) from exc

    try:
        data = response.json()
    except ValueError:
        data = {}

    return response.status_code, data


def exchange_code(code):
    """Troca o código da autorização por (token de longa duração, e-mail)."""
    status, data = _token_request({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": _config()["redirect_uri"],
    })

    if status != 200 or not data.get("access_token"):
        raise GoogleCalendarError(
            "Não foi possível concluir a autorização no Google."
        )

    if not data.get("refresh_token"):
        raise GoogleCalendarError(
            "O Google não devolveu a autorização permanente. Remova o "
            "acesso do Prospecte OS em myaccount.google.com/permissions "
            "e conecte de novo."
        )

    if "calendar.readonly" not in data.get("scope", ""):
        raise GoogleCalendarError(
            "A permissão de leitura da agenda não foi concedida. "
            "Conecte de novo e marque a opção da agenda."
        )

    email = None

    try:
        info = requests.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {data['access_token']}"},
            timeout=TIMEOUT_SECONDS,
        )

        if info.ok:
            email = info.json().get("email")
    except (requests.RequestException, ValueError):
        pass

    return data["refresh_token"], email


def _access_token(refresh_token):
    """Token de curta duração para chamar a API da agenda."""
    status, data = _token_request({
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })

    if status == 200 and data.get("access_token"):
        return data["access_token"]

    if data.get("error") == "invalid_grant":
        raise GoogleCalendarError(
            "O acesso à agenda foi revogado ou expirou. Conecte de novo."
        )

    raise GoogleCalendarError("O Google recusou a renovação do acesso.")


# ============================================================
# CONEXÕES NO BANCO
# ============================================================

def save_connection(user_id, refresh_token, email):
    encrypted = _fernet().encrypt(refresh_token.encode()).decode()

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO user_google_connections (
                    user_id, google_email, refresh_token_encrypted
                )
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    google_email = EXCLUDED.google_email,
                    refresh_token_encrypted = EXCLUDED.refresh_token_encrypted,
                    status = 'connected',
                    last_error = NULL,
                    connected_at = now()
                """,
                (user_id, email, encrypted),
            )

        conn.commit()


def list_connections(user_ids=None, include_token=False):
    """Conexões dos usuários ativos (todas, ou só as dos ids informados)."""
    query = """
        SELECT
            g.user_id,
            u.name AS user_name,
            g.google_email,
            g.refresh_token_encrypted,
            g.status,
            g.last_error,
            g.connected_at,
            g.last_synced_at
        FROM user_google_connections g
        JOIN users u ON u.id = g.user_id
        WHERE u.is_active = TRUE
    """

    params = {}

    if user_ids is not None:
        query += " AND g.user_id = ANY(%(user_ids)s::uuid[])"
        params["user_ids"] = list(user_ids)

    query += " ORDER BY u.name"

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

    connections = []

    for row in rows:
        connection = {
            "user_id": str(row["user_id"]),
            "user_name": row["user_name"],
            "google_email": row["google_email"],
            "status": row["status"],
            "last_error": row["last_error"],
            # Horários já no fuso de Brasília, prontos para a tela.
            "connected_at": row["connected_at"].astimezone(APP_TZ),
            "last_synced_at": (
                row["last_synced_at"].astimezone(APP_TZ)
                if row["last_synced_at"]
                else None
            ),
        }

        if include_token:
            try:
                connection["refresh_token"] = _fernet().decrypt(
                    row["refresh_token_encrypted"].encode()
                ).decode()
            except InvalidToken:
                connection["refresh_token"] = None

        connections.append(connection)

    return connections


def get_connection(user_id):
    connections = list_connections([user_id])

    return connections[0] if connections else None


def disconnect(user_id):
    """Revoga o acesso no Google e apaga a conexão. Os eventos já copiados ficam."""
    connections = list_connections([user_id], include_token=True)

    if connections and connections[0].get("refresh_token"):
        try:
            requests.post(
                REVOKE_URL,
                data={"token": connections[0]["refresh_token"]},
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException:
            # A conexão é apagada mesmo se o Google não responder.
            pass

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM user_google_connections WHERE user_id = %s",
                (user_id,),
            )

        conn.commit()


# ============================================================
# EVENTOS
# ============================================================

def parse_events(items):
    """
    Eventos do Google que contam como tempo de trabalho:
    [(id, título, descrição, início, fim), ...].

    Ficam de fora: evento de dia inteiro (não tem hora), cancelado,
    recusado pelo próprio dono da agenda e evento sem duração.
    """
    events = []

    for item in items:
        if item.get("status") == "cancelled":
            continue

        start = (item.get("start") or {}).get("dateTime")
        end = (item.get("end") or {}).get("dateTime")

        if not start or not end:
            continue

        declined = any(
            attendee.get("self")
            and attendee.get("responseStatus") == "declined"
            for attendee in item.get("attendees") or []
        )

        if declined:
            continue

        try:
            starts_at = datetime.fromisoformat(start.replace("Z", "+00:00"))
            ends_at = datetime.fromisoformat(end.replace("Z", "+00:00"))
        except ValueError:
            continue

        if ends_at <= starts_at:
            continue

        events.append((
            item["id"],
            (item.get("summary") or "(sem título)")[:255],
            item.get("description"),
            starts_at,
            ends_at,
        ))

    return events


def fetch_events(access_token, time_min, time_max):
    """Lê a agenda principal no intervalo, seguindo a paginação."""
    params = {
        "timeMin": time_min.isoformat(),
        "timeMax": time_max.isoformat(),
        # Eventos recorrentes vêm abertos, uma ocorrência por linha.
        "singleEvents": "true",
        "maxResults": 2500,
        "fields": (
            "nextPageToken,"
            "items(id,status,summary,description,start,end,"
            "attendees(self,responseStatus))"
        ),
    }

    items = []

    while True:
        try:
            response = requests.get(
                EVENTS_URL,
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise GoogleCalendarError(
                "Não foi possível comunicar com o Google Agenda."
            ) from exc

        if response.status_code != 200:
            raise GoogleCalendarError(
                "O Google Agenda recusou a leitura dos eventos "
                f"(código {response.status_code})."
            )

        data = response.json()
        items.extend(data.get("items", []))

        if not data.get("nextPageToken"):
            return parse_events(items)

        params["pageToken"] = data["nextPageToken"]


def _fetch_user(connection, now):
    """Roda em thread: só fala com o Google, não toca no banco."""
    past_days = (
        SYNC_PAST_DAYS
        if connection["last_synced_at"]
        else FIRST_SYNC_PAST_DAYS
    )

    time_min = now - timedelta(days=past_days)
    time_max = now + timedelta(days=SYNC_FUTURE_DAYS)

    result = {
        "user_id": connection["user_id"],
        "time_min": time_min,
        "time_max": time_max,
        "events": [],
        "error": None,
        "revoked": False,
    }

    try:
        if not connection.get("refresh_token"):
            raise GoogleCalendarError(
                "Não foi possível ler o token salvo. Conecte de novo."
            )

        result["events"] = fetch_events(
            _access_token(connection["refresh_token"]), time_min, time_max
        )

    except GoogleCalendarError as exc:
        result["error"] = str(exc)
        result["revoked"] = "revogado" in str(exc)

    except Exception as exc:
        print(f"ERRO AO LER AGENDA DE {connection['user_name']}: {exc}")
        result["error"] = "Erro inesperado ao ler a agenda."

    return result


def _save_results(results, classify, conn):
    """Grava tudo em uma transação. Usuário com erro mantém o que já tinha."""
    rows = []

    with conn.pipeline(), conn.cursor() as cur:
        for result in results:
            user_id = result["user_id"]

            if result["error"]:
                cur.execute(
                    """
                    UPDATE user_google_connections
                    SET
                        last_error = %s,
                        status = %s
                    WHERE user_id = %s
                    """,
                    (
                        result["error"][:500],
                        "revoked" if result["revoked"] else "connected",
                        user_id,
                    ),
                )
                continue

            # Substitui os eventos da janela: o que foi apagado ou
            # remarcado no Google some daqui também.
            cur.execute(
                """
                DELETE FROM calendar_events
                WHERE user_id = %s
                  AND source = 'google_calendar'
                  AND starts_at >= %s
                  AND starts_at < %s
                """,
                (user_id, result["time_min"], result["time_max"]),
            )

            for event_id, title, description, starts_at, ends_at in (
                result["events"]
            ):
                client_id, category_id = classify(title)

                rows.append((
                    user_id, client_id, category_id, event_id, title,
                    description, starts_at, ends_at,
                ))

            cur.execute(
                """
                UPDATE user_google_connections
                SET
                    last_synced_at = now(),
                    last_error = NULL,
                    status = 'connected'
                WHERE user_id = %s
                """,
                (user_id,),
            )

        if rows:
            cur.executemany(
                """
                INSERT INTO calendar_events (
                    user_id, client_id, category_id, google_event_id,
                    title, description, starts_at, ends_at, source
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'google_calendar')
                ON CONFLICT (user_id, google_event_id)
                DO UPDATE SET
                    client_id = EXCLUDED.client_id,
                    category_id = EXCLUDED.category_id,
                    title = EXCLUDED.title,
                    description = EXCLUDED.description,
                    starts_at = EXCLUDED.starts_at,
                    ends_at = EXCLUDED.ends_at,
                    updated_at = now()
                """,
                rows,
            )

    conn.commit()


def sync_calendars(classify, user_ids=None, force=False):
    """
    Sincroniza as agendas conectadas (todas, ou só as dos ids).

    classify: função título -> (client_id, category_id), montada por
    agenda_service.build_classifier().

    Retorna {"synced": n, "errors": n, "skipped": n, "events": n}.
    """
    now = datetime.now(timezone.utc)
    recent = now - timedelta(minutes=MIN_SYNC_INTERVAL_MINUTES)

    connections = list_connections(user_ids, include_token=True)

    pending = [
        connection for connection in connections
        if force
        or not connection["last_synced_at"]
        or connection["last_synced_at"] < recent
    ]

    if not pending:
        return {
            "synced": 0, "errors": 0, "events": 0,
            "skipped": len(connections),
        }

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(
            lambda connection: _fetch_user(connection, now), pending
        ))

    with get_db_connection() as conn:
        _save_results(results, classify, conn)

    errors = sum(1 for result in results if result["error"])

    return {
        "synced": len(results) - errors,
        "errors": errors,
        "skipped": len(connections) - len(pending),
        "events": sum(len(result["events"]) for result in results),
    }
