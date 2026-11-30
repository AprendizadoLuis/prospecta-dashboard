"""
Configurações ajustáveis do painel de gestão.

Cada parâmetro tem um valor padrão aqui; a tabela app_settings guarda
somente o que foi alterado pela tela de Configurações.
"""

from contextlib import contextmanager

from psycopg.types.json import Jsonb

from services.auth_service import get_db_connection


# chave -> (grupo, rótulo, padrão, mínimo, máximo)
SETTING_DEFINITIONS = {
    "load_idle_below": (
        "load", "Ocioso: ocupação abaixo de (%)", 50, 1, 500,
    ),
    "load_healthy_until": (
        "load", "Saudável: ocupação até (%)", 90, 1, 500,
    ),
    "load_limit_until": (
        "load", "No limite: ocupação até (%)", 110, 1, 500,
    ),
    "idle_days": (
        "load", "Ocioso de verdade: dias sem atividade", 3, 1, 90,
    ),
    "flag_red_overdue_days": (
        "flags", "Red: tarefa atrasada há mais de (dias)", 3, 0, 90,
    ),
    "flag_red_overdue_count": (
        "flags", "Red: quantidade de tarefas atrasadas", 2, 1, 50,
    ),
    "flag_red_no_delivery_days": (
        "flags", "Red: dias sem nenhuma tarefa concluída", 14, 1, 365,
    ),
    "flag_yellow_waiting_days": (
        "flags", "Yellow: aguardando cliente há mais de (dias)", 5, 1, 90,
    ),
    "flag_yellow_no_activity_days": (
        "flags", "Yellow: dias sem nenhuma atividade", 7, 1, 365,
    ),
    "pace_warning_amount": (
        "pace", "Atenção: diferença na semana acima de (R$)", 100, 1,
        10_000_000,
    ),
    "pace_critical_amount": (
        "pace", "Crítico: diferença na semana acima de (R$)", 300, 1,
        10_000_000,
    ),
}

SETTING_GROUPS = {
    "load": "Carga dos gestores",
    "flags": "Flags dos clientes",
    "pace": "Pace de investimento",
}

DEFAULT_SETTINGS = {
    key: definition[2]
    for key, definition in SETTING_DEFINITIONS.items()
}


@contextmanager
def use_connection(conn=None):
    """Reaproveita a conexão recebida ou abre uma nova."""
    if conn is not None:
        yield conn
        return

    with get_db_connection() as new_conn:
        yield new_conn


def parse_settings(form):
    """
    Valida os valores vindos do formulário.

    Retorna (valores, erro). Quando há erro, valores é None.
    """
    values = {}

    for key, (_, label, _, minimum, maximum) in SETTING_DEFINITIONS.items():
        raw = str(form.get(key, "")).strip()

        try:
            value = int(raw)
        except ValueError:
            return None, f"Informe um número inteiro em: {label}."

        if value < minimum or value > maximum:
            return None, (
                f"O valor de \"{label}\" deve ficar "
                f"entre {minimum} e {maximum}."
            )

        values[key] = value

    if not (
        values["load_idle_below"]
        < values["load_healthy_until"]
        < values["load_limit_until"]
    ):
        return None, (
            "Os limites de carga precisam crescer: "
            "ocioso < saudável < no limite."
        )

    if values["pace_warning_amount"] >= values["pace_critical_amount"]:
        return None, (
            "No pace de investimento, o valor de crítico precisa ser "
            "maior que o de atenção."
        )

    return values, None


def get_settings(conn=None):
    """Valores atuais: os padrões sobrepostos pelo que está no banco."""
    settings = dict(DEFAULT_SETTINGS)

    with use_connection(conn) as active_conn:
        with active_conn.cursor() as cur:
            cur.execute("SELECT key, value FROM app_settings")
            rows = cur.fetchall()

    for key, value in rows:
        if key in settings and isinstance(value, int):
            settings[key] = value

    return settings


def save_settings(values, actor_id):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for key, value in values.items():
                cur.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_by)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (key)
                    DO UPDATE SET
                        value = EXCLUDED.value,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = now()
                    """,
                    (key, Jsonb(value), actor_id),
                )

        conn.commit()


def list_setting_fields(settings):
    """Campos agrupados para montar o formulário de Configurações."""
    groups = []

    for group_key, group_label in SETTING_GROUPS.items():
        fields = [
            {
                "key": key,
                "label": label,
                "value": settings[key],
                "min": minimum,
                "max": maximum,
            }
            for key, (group, label, _, minimum, maximum)
            in SETTING_DEFINITIONS.items()
            if group == group_key
        ]

        groups.append({"label": group_label, "fields": fields})

    return groups


# ============================================================
# APROVADOR PADRÃO DAS TAREFAS
# Fica na mesma tabela, numa chave à parte: não é um número e não
# entra no formulário das regras.
# ============================================================

DEFAULT_APPROVER_KEY = "default_approver_id"


def get_default_approver_id(conn=None):
    """Id do aprovador padrão, ou None se ninguém foi definido."""
    with use_connection(conn) as active_conn:
        with active_conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.value
                FROM app_settings s
                JOIN users u ON u.id::text = s.value #>> '{}'
                WHERE s.key = %s
                  AND u.is_active
                """,
                (DEFAULT_APPROVER_KEY,),
            )
            row = cur.fetchone()

    return row[0] if row and isinstance(row[0], str) else None


def save_default_approver_id(user_id, actor_id):
    """`user_id` None remove o aprovador padrão."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if user_id:
                cur.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_by)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (key)
                    DO UPDATE SET
                        value = EXCLUDED.value,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = now()
                    """,
                    (DEFAULT_APPROVER_KEY, Jsonb(str(user_id)), actor_id),
                )
            else:
                cur.execute(
                    "DELETE FROM app_settings WHERE key = %s",
                    (DEFAULT_APPROVER_KEY,),
                )

        conn.commit()
