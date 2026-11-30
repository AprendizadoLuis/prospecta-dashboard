"""
Conexão do Google Ads de cada cliente (somente leitura).

Fluxo:
  1. Na tela do cliente, alguém autoriza o acesso (OAuth) com a conta
     Google que enxerga as contas de anúncio do cliente. O token de
     longa duração fica criptografado em client_google_ads_connections.
  2. Escolhem-se as contas de anúncio do cliente
     (client_google_ads_accounts). Conta que está dentro de uma conta
     administradora (MCC) guarda o ID dela, exigido em toda consulta.
  3. A sincronização (services/google_ads_overview_service.py) copia os
     números para o banco; o Overview só lê o banco.

Configuração (variáveis de ambiente):
    GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI
        o mesmo cliente OAuth do login e da Agenda
    GOOGLE_ADS_API_VERSION
        opcional; troca a versão da API sem mexer no código

Desde 09/09/2026 o Google Ads não usa mais token de desenvolvedor: o
nível de acesso à API é o do projeto do Google Cloud dono do cliente
OAuth. Com o nível Test só contas de teste respondem; contas reais
pedem Explorer ou acima (Google Cloud > Google Ads API > Overview).
"""

import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import requests
from cryptography.fernet import InvalidToken
from psycopg.rows import dict_row

from services.auth_service import get_db_connection

# O Google Ads usa o mesmo cliente OAuth cadastrado no Google Cloud para
# o login e a Agenda: mesma configuração, mesmo endereço de retorno e
# mesma chave de criptografia dos tokens.
from services.google_calendar_service import (
    AUTH_URL,
    USERINFO_URL,
    GoogleCalendarError,
)
from services.google_calendar_service import _config as _oauth_config
from services.google_calendar_service import _fernet as _calendar_fernet
from services.google_calendar_service import _token_request

API_VERSION = "v" + os.getenv("GOOGLE_ADS_API_VERSION", "26").lstrip("v")
API_URL = f"https://googleads.googleapis.com/{API_VERSION}"

# Leitura do Google Ads, mais o e-mail para mostrar qual conta Google
# está conectada.
SCOPES = "openid email https://www.googleapis.com/auth/adwords"

# Contas que não aceitam mais consultas: nem aparecem para escolha.
CLOSED_STATUSES = {"CANCELED", "CLOSED"}

TIMEOUT_SECONDS = 30

MAX_WORKERS = 8


class GoogleAdsError(Exception):
    pass


class GoogleAdsRevoked(GoogleAdsError):
    """O acesso foi revogado ou expirou: só reconectando."""


# ============================================================
# CONFIGURAÇÃO
# ============================================================

def _config():
    try:
        return _oauth_config()
    except GoogleCalendarError as exc:
        raise GoogleAdsError(
            "A conexão com o Google ainda não foi configurada no servidor."
        ) from exc


def is_configured():
    try:
        _config()
    except GoogleAdsError:
        return False

    return True


def _fernet():
    try:
        return _calendar_fernet()
    except GoogleCalendarError as exc:
        raise GoogleAdsError(str(exc)) from exc


def _token(payload):
    try:
        return _token_request(payload)
    except GoogleCalendarError as exc:
        raise GoogleAdsError("Não foi possível comunicar com o Google.") from exc


def format_customer_id(customer_id):
    """'1234567890' -> '123-456-7890', como o Google Ads mostra."""
    digits = "".join(ch for ch in str(customer_id or "") if ch.isdigit())

    if len(digits) != 10:
        return digits

    return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"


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
        # offline + consent garantem o token de longa duração. O app OAuth
        # é interno: só contas Google da agência autorizam, e a escolha de
        # conta evita usar sem querer outra conta logada no navegador.
        "access_type": "offline",
        "prompt": "consent select_account",
    })


def exchange_code(code):
    """Troca o código da autorização por (token de longa duração, e-mail)."""
    status, data = _token({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": _config()["redirect_uri"],
    })

    if status != 200 or not data.get("access_token"):
        raise GoogleAdsError(
            "Não foi possível concluir a autorização no Google."
        )

    if "auth/adwords" not in data.get("scope", ""):
        raise GoogleAdsError(
            "A permissão de acesso ao Google Ads não foi concedida. "
            "Conecte de novo e marque a opção do Google Ads."
        )

    if not data.get("refresh_token"):
        raise GoogleAdsError(
            "O Google não devolveu a autorização permanente. Remova o "
            "acesso do Prospecte OS em myaccount.google.com/permissions "
            "e conecte de novo."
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


def access_token(refresh_token):
    """Token de curta duração para chamar a API do Google Ads."""
    status, data = _token({
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })

    if status == 200 and data.get("access_token"):
        return data["access_token"]

    if data.get("error") == "invalid_grant":
        raise GoogleAdsRevoked(
            "O acesso ao Google Ads foi revogado ou expirou. Reconecte no "
            "cadastro do cliente."
        )

    raise GoogleAdsError("O Google recusou a renovação do acesso ao Google Ads.")


# ============================================================
# API DO GOOGLE ADS
# ============================================================

# Erros de configuração do projeto no Google Cloud, que a pessoa resolve
# lá e não no sistema. Os demais seguem com a explicação do Google.
SETUP_ERRORS = {
    "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION": (
        "o projeto do Google Cloud ainda só tem acesso a contas de teste. "
        "As contas reais funcionam depois que o Google aprovar o nível "
        "Explorer (Google Cloud > Google Ads API)."
    ),
    "PROJECT_DISABLED": (
        "a Google Ads API não está ativada no projeto do Google Cloud."
    ),
    "MISSING_TOS": (
        "falta aceitar os termos de uso da Google Ads API no Google Cloud "
        "(Google Ads API > Overview)."
    ),
}

# Nome antigo do erro de acesso só a contas de teste.
SETUP_ERRORS["DEVELOPER_TOKEN_NOT_APPROVED"] = SETUP_ERRORS[
    "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION"
]


def _error_message(response):
    """O motivo do erro, como o Google Ads explica."""
    try:
        data = response.json()
    except ValueError:
        data = {}

    error = (data.get("error") if isinstance(data, dict) else None) or {}

    # A lista detalhada é a que diz o motivo real; nem toda resposta traz.
    for detail in error.get("details") or []:
        for item in detail.get("errors") or []:
            for code in (item.get("errorCode") or {}).values():
                if code in SETUP_ERRORS:
                    return SETUP_ERRORS[code]

            if item.get("message"):
                return item["message"]

    return error.get("message") or f"código {response.status_code}"


def _api(method, path, token, login_customer_id=None, body=None):
    # Sem o cabeçalho developer-token: o Google ignora desde que o token
    # foi aposentado e avisou que vai passar a recusar.
    headers = {"Authorization": f"Bearer {token}"}

    if login_customer_id:
        headers["login-customer-id"] = login_customer_id

    try:
        response = requests.request(
            method,
            f"{API_URL}/{path}",
            headers=headers,
            json=body,
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        raise GoogleAdsError(
            "Não foi possível comunicar com o Google Ads."
        ) from exc

    if response.status_code != 200:
        raise GoogleAdsError(
            f"O Google Ads recusou a consulta: {_error_message(response)}"
        )

    return response.json()


def search(customer_id, token, query, login_customer_id=None):
    """Roda uma consulta GAQL na conta, seguindo a paginação."""
    body = {"query": query}
    rows = []

    while True:
        data = _api(
            "POST",
            f"customers/{customer_id}/googleAds:search",
            token,
            login_customer_id,
            body,
        )

        rows.extend(data.get("results", []))

        if not data.get("nextPageToken"):
            return rows

        body = {"query": query, "pageToken": data["nextPageToken"]}


# ============================================================
# CONTAS DE ANÚNCIO
# ============================================================

# Numa conta comum, devolve só ela mesma. Numa conta administradora
# (MCC), devolve ela e todas as contas abaixo dela, em qualquer nível.
ACCOUNTS_QUERY = """
    SELECT
        customer_client.id,
        customer_client.descriptive_name,
        customer_client.currency_code,
        customer_client.status,
        customer_client.manager
    FROM customer_client
"""


def parse_customer_clients(root_id, rows):
    """
    Contas de anúncio encontradas a partir de uma conta com acesso
    direto: [{"id", "name", "currency", "status", "login_customer_id",
    "manager_name"}, ...].

    Contas administradoras não têm números próprios e ficam de fora,
    assim como as canceladas ou encerradas.
    """
    clients = [row.get("customerClient") or {} for row in rows]

    root = next(
        (client for client in clients if str(client.get("id")) == root_id),
        {},
    )

    # Nome da MCC por onde o acesso passa (None = acesso direto).
    via = (
        (root.get("descriptiveName") or format_customer_id(root_id))
        if root.get("manager")
        else None
    )

    return [
        {
            "id": str(client["id"]),
            "name": (
                client.get("descriptiveName")
                or format_customer_id(client["id"])
            ),
            "currency": client.get("currencyCode"),
            "status": client.get("status"),
            "login_customer_id": root_id,
            "manager_name": via,
        }
        for client in clients
        if client.get("id")
        and not client.get("manager")
        and client.get("status") not in CLOSED_STATUSES
    ]


def merge_accounts(account_lists):
    """
    Junta as contas de todas as contas com acesso direto, sem repetir.

    A mesma conta pode aparecer direto e dentro de uma MCC: fica o
    acesso direto, que não depende do vínculo com a MCC.
    """
    merged = {}

    for accounts in account_lists:
        for account in accounts:
            current = merged.get(account["id"])

            if current is None or (
                current["manager_name"] and not account["manager_name"]
            ):
                merged[account["id"]] = account

    return sorted(
        merged.values(), key=lambda account: account["name"].lower()
    )


def list_ad_accounts(refresh_token):
    """Contas de anúncio que a conta Google autorizada enxerga."""
    token = access_token(refresh_token)

    data = _api("GET", "customers:listAccessibleCustomers", token)
    root_ids = [
        name.removeprefix("customers/")
        for name in data.get("resourceNames", [])
    ]

    def accounts_under(root_id):
        try:
            rows = search(root_id, token, ACCOUNTS_QUERY, root_id)
        except GoogleAdsError as exc:
            # Ex.: conta cancelada, que o Google ainda lista mas não
            # aceita consultas. As outras continuam.
            print(f"ERRO AO LISTAR CONTAS GOOGLE ADS DE {root_id}: {exc}")
            return None, str(exc)

        return parse_customer_clients(root_id, rows), None

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        results = list(executor.map(accounts_under, root_ids))

    accounts = merge_accounts(
        found for found, _ in results if found is not None
    )

    errors = [error for _, error in results if error]

    # Nenhuma conta e só erros: o motivo é o que a pessoa precisa ver
    # (ex.: projeto do Google Cloud ainda sem acesso a contas reais).
    if not accounts and errors:
        raise GoogleAdsError(errors[0])

    return accounts


# ============================================================
# CONEXÕES NO BANCO
# ============================================================

def get_client_connection(client_id, include_token=False):
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    id, google_email, refresh_token_encrypted, status,
                    last_error, connected_at
                FROM client_google_ads_connections
                WHERE client_id = %s
                """,
                (client_id,),
            )
            row = cur.fetchone()

    if not row:
        return None

    connection = {
        "id": str(row["id"]),
        "google_email": row["google_email"],
        "status": row["status"],
        "last_error": row["last_error"],
        "connected_at": row["connected_at"],
    }

    if include_token:
        try:
            connection["refresh_token"] = _fernet().decrypt(
                row["refresh_token_encrypted"].encode()
            ).decode()
        except InvalidToken as exc:
            raise GoogleAdsError(
                "Não foi possível ler o token salvo para este cliente. "
                "Reconecte o Google Ads."
            ) from exc

    return connection


def get_refresh_tokens(client_ids, conn):
    """
    Tokens de vários clientes em uma única consulta: {client_id: token}.

    Só entram conexões com status 'connected'. Um token que não pode ser
    lido é ignorado (o cliente fica fora do resultado).
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT client_id, refresh_token_encrypted
            FROM client_google_ads_connections
            WHERE client_id = ANY(%s::uuid[])
              AND status = 'connected'
            """,
            (list(client_ids),),
        )
        rows = cur.fetchall()

    fernet = _fernet()
    tokens = {}

    for client_id, encrypted in rows:
        try:
            tokens[str(client_id)] = fernet.decrypt(encrypted.encode()).decode()
        except InvalidToken:
            print(f"TOKEN GOOGLE ADS ILEGÍVEL PARA O CLIENTE {client_id}")

    return tokens


def save_connection(client_id, refresh_token, email):
    """
    Grava (ou renova) a conexão do cliente. Reconectar mantém o mesmo
    ID, então as contas já escolhidas continuam valendo.
    """
    encrypted = _fernet().encrypt(refresh_token.encode()).decode()

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO client_google_ads_connections (
                    client_id, google_email, refresh_token_encrypted
                )
                VALUES (%s, %s, %s)
                ON CONFLICT (client_id)
                DO UPDATE SET
                    google_email = EXCLUDED.google_email,
                    refresh_token_encrypted = EXCLUDED.refresh_token_encrypted,
                    status = 'connected',
                    last_error = NULL,
                    connected_at = now()
                RETURNING id
                """,
                (client_id, email, encrypted),
            )
            connection_id = cur.fetchone()[0]

        conn.commit()

    return str(connection_id)


def save_selected_accounts(client_id, connection_id, accounts, selected_ids):
    selected_ids = set(selected_ids)
    selected = [account for account in accounts if account["id"] in selected_ids]

    if not selected:
        raise GoogleAdsError("Selecione pelo menos uma conta de anúncio.")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM client_google_ads_accounts WHERE client_id = %s",
                (client_id,),
            )

            cur.executemany(
                """
                INSERT INTO client_google_ads_accounts (
                    client_id, connection_id, customer_id, customer_name,
                    login_customer_id, currency_code
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        client_id,
                        connection_id,
                        account["id"],
                        account["name"],
                        account["login_customer_id"],
                        account["currency"],
                    )
                    for account in selected
                ],
            )

        conn.commit()


def get_selected_account_ids(client_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT customer_id
                FROM client_google_ads_accounts
                WHERE client_id = %s
                """,
                (client_id,),
            )
            rows = cur.fetchall()

    return {row[0] for row in rows}


def disconnect_client(client_id):
    """
    Apaga a conexão e as contas escolhidas. Os números já copiados ficam.

    O acesso não é revogado no Google: a mesma conta Google costuma
    estar conectada a outros clientes (a MCC da agência, por exemplo) e
    à Agenda, e revogar derrubaria todas essas conexões juntas.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM client_google_ads_connections WHERE client_id = %s",
                (client_id,),
            )

        conn.commit()
