"""
Dados de demonstração para a área de gestão de tarefas.

Cria 4 gestores, 12 clientes e tarefas variadas (abertas, atrasadas,
aguardando cliente, concluídas nas últimas 8 semanas) com histórico.

Uso:
    python scripts/seed_demo.py            cria os dados de demonstração
    python scripts/seed_demo.py --remove   remove tudo o que foi criado

Tudo o que o seed cria é marcado para poder ser removido depois:
    usuários -> e-mail terminado em @demo.prospecte.invalid
    clientes -> observações começando com [DEMO]
Os usuários de demonstração não conseguem fazer login.
"""

import os
import random
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

APP_TZ = ZoneInfo("America/Sao_Paulo")

DEMO_EMAIL_DOMAIN = "@demo.prospecte.invalid"
DEMO_NOTES_PREFIX = "[DEMO]"

# (nome, capacidade semanal, % de entregas no prazo, concluídas por semana,
#  semanas mais recentes sem nenhuma entrega)
GESTORES = [
    ("Ana Souza (demo)", 40, 0.70, (4, 6), 0),
    ("Bruno Lima (demo)", 40, 0.92, (3, 5), 0),
    ("Carla Dias (demo)", 30, 0.85, (3, 4), 0),
    ("Diego Reis (demo)", 20, 0.60, (0, 2), 2),
]

# Tarefa aberta:
# (título, tipo, prioridade, status, estimativa, prazo em dias a partir de
#  hoje, dias desde a última movimentação)
CLIENTS = [
    # ---------------- Ana: sobrecarregada ----------------
    ("Clínica Aurora (demo)", "Saúde", 0, [
        ("Subir campanha de captação", "campaign", "high", "in_progress", 8, 1, 1),
        ("Criar 6 criativos de remarketing", "creative", "medium", "pending", 6, 3, 2),
        ("Relatório mensal de performance", "report", "medium", "pending", 3, 4, 1),
    ]),
    ("Odonto Prime (demo)", "Saúde", 0, [
        ("Otimizar campanhas de implante", "optimization", "urgent", "in_progress", 4, -1, 1),
        ("Reunião de alinhamento mensal", "meeting", "medium", "pending", 1.5, 2, 3),
        ("Novos criativos de vídeo", "creative", "high", "pending", 8, 4, 2),
    ]),
    ("Academia Pulse (demo)", "Fitness", 0, [
        ("Reestruturar conta de anúncios", "campaign", "high", "in_progress", 8, 2, 1),
        ("Ajustar públicos semelhantes", "optimization", "medium", "pending", 4, 0, 2),
        ("Responder dúvidas sobre o relatório", "support", "low", "pending", 1, 1, 1),
    ]),
    ("Imobiliária Horizonte (demo)", "Imobiliário", 0, [
        ("Campanha de lançamento do residencial", "campaign", "urgent", "pending", 8, 3, 1),
        ("Relatório quinzenal", "report", "medium", "in_review", 2, 0, 1),
        ("Trocar criativos com baixa performance", "creative", "medium", "pending", 4, -5, 6),
    ]),

    # ---------------- Bruno: saudável ----------------
    ("Pet Feliz (demo)", "Pet shop", 1, [
        ("Otimização semanal", "optimization", "medium", "in_progress", 3, 1, 0),
        ("Criar campanha de banho e tosa", "campaign", "medium", "pending", 6, 3, 1),
    ]),
    ("Restaurante Sabor e Arte (demo)", "Alimentação", 1, [
        ("Relatório mensal", "report", "medium", "in_review", 3, 1, 1),
        ("Criativos do cardápio novo", "creative", "high", "pending", 5, 0, 1),
    ]),
    ("Ótica Visão Clara (demo)", "Varejo", 1, [
        ("Onboarding: acessos e pixel", "onboarding", "high", "in_progress", 4, 2, 1),
        ("Reunião de kickoff", "meeting", "medium", "pending", 1, 1, 2),
        ("Otimizar campanha de lentes", "optimization", "low", "pending", 2, -1, 2),
    ]),

    # ---------------- Carla: no limite ----------------
    ("Escola Saber (demo)", "Educação", 2, [
        ("Campanha de matrículas", "campaign", "high", "in_progress", 8, 2, 0),
        ("Aprovação dos criativos de matrícula", "creative", "medium", "waiting_client", 4, 1, 7),
    ]),
    ("Auto Center Turbo (demo)", "Automotivo", 2, [
        ("Otimização das campanhas de revisão", "optimization", "medium", "pending", 4, 3, 1),
        ("Relatório mensal", "report", "medium", "pending", 3, 4, 1),
    ]),
    ("Studio Bella (demo)", "Beleza", 2, [
        ("Criar campanha de agendamentos", "campaign", "medium", "in_progress", 6, 1, 0),
        ("Suporte: conta de anúncios bloqueada", "support", "urgent", "in_progress", 2, 0, 0),
        ("Reunião de resultados", "meeting", "low", "pending", 1.5, 3, 1),
    ]),

    # ---------------- Diego: ocioso de verdade ----------------
    ("Construtora Alicerce (demo)", "Construção", 3, [
        ("Relatório mensal", "report", "medium", "pending", None, -2, 8),
        ("Otimizar campanha de leads", "optimization", "medium", "pending", 2, -4, 8),
    ]),
    ("Farmácia Vida (demo)", "Saúde", 3, [
        ("Planejar campanhas do trimestre", "campaign", "low", "pending", None, 6, 9),
    ]),
]

COMPLETED_TITLES = {
    "campaign": "Subir campanha",
    "creative": "Produzir criativos",
    "optimization": "Otimização semanal",
    "report": "Relatório de performance",
    "onboarding": "Onboarding do cliente",
    "meeting": "Reunião com o cliente",
    "support": "Atendimento ao cliente",
    "other": "Demanda interna",
}

COMPLETED_TYPES = [
    "optimization", "optimization", "optimization",
    "creative", "creative",
    "campaign", "campaign",
    "report", "report",
    "meeting",
    "support",
    "onboarding",
    "other",
]

ESTIMATES = [0.5, 1, 1, 2, 2, 2, 4, 4, 8]


def _demo_ids(cur):
    cur.execute(
        "SELECT id FROM users WHERE email LIKE %s",
        ("%" + DEMO_EMAIL_DOMAIN,),
    )
    user_ids = [row[0] for row in cur.fetchall()]

    cur.execute(
        "SELECT id FROM clients WHERE notes LIKE %s",
        (DEMO_NOTES_PREFIX + "%",),
    )
    client_ids = [row[0] for row in cur.fetchall()]

    return user_ids, client_ids


def remove(conn):
    with conn.cursor() as cur:
        user_ids, client_ids = _demo_ids(cur)

        if not user_ids and not client_ids:
            print("Nenhum dado de demonstração encontrado.")
            return

        # task_events é apagada em cascata junto com as tarefas.
        cur.execute(
            "DELETE FROM tasks WHERE client_id = ANY(%s)",
            (client_ids,),
        )
        tasks = cur.rowcount

        cur.execute(
            "DELETE FROM clients WHERE id = ANY(%s)",
            (client_ids,),
        )

        try:
            cur.execute(
                "DELETE FROM users WHERE id = ANY(%s)",
                (user_ids,),
            )
        except psycopg.errors.ForeignKeyViolation:
            conn.rollback()
            print(
                "Não removi nada: existe tarefa real criada por ou atribuída "
                "a um usuário de demonstração. Reatribua essas tarefas e "
                "rode o comando de novo."
            )
            return

    conn.commit()

    print(
        f"Removidos: {len(user_ids)} gestores, {len(client_ids)} clientes "
        f"e {tasks} tarefas de demonstração."
    )


def _event(task_id, actor_id, event_type, old, new, when):
    return (uuid4(), task_id, actor_id, event_type, old, new, when)


def _build_open_task(spec, client_id, gestor_id, now):
    title, task_type, priority, status, estimate, due_in, age = spec

    task_id = uuid4()
    changed_at = now - timedelta(days=age, hours=2)
    created_at = changed_at - timedelta(days=2)
    started_at = None

    events = [_event(task_id, gestor_id, "created", None, "pending", created_at)]

    if status == "in_progress":
        started_at = changed_at
        events.append(
            _event(task_id, gestor_id, "status", "pending", "in_progress", changed_at)
        )

    elif status in ("in_review", "waiting_client"):
        started_at = changed_at - timedelta(days=1)
        events.append(
            _event(task_id, gestor_id, "status", "pending", "in_progress", started_at)
        )
        events.append(
            _event(task_id, gestor_id, "status", "in_progress", status, changed_at)
        )

    due_date = (now + timedelta(days=due_in)).replace(
        hour=18, minute=0, second=0, microsecond=0
    )

    task = (
        task_id, client_id, gestor_id, gestor_id, title, status, priority,
        task_type, estimate, due_date, started_at, None, created_at,
        events[-1][-1],
    )

    return task, events


def _build_completed_task(rng, client_id, gestor_id, on_time_rate, days_ago, now):
    task_type = rng.choice(COMPLETED_TYPES)
    estimate = rng.choice(ESTIMATES)

    task_id = uuid4()

    completed_at = (now - timedelta(days=days_ago)).replace(
        hour=rng.randint(9, 18), minute=rng.choice((0, 15, 30, 45))
    )
    started_at = completed_at - timedelta(hours=rng.randint(3, 60))
    created_at = started_at - timedelta(days=rng.randint(1, 3))

    if rng.random() < on_time_rate:
        due_date = completed_at + timedelta(days=rng.randint(0, 3))
    else:
        due_date = completed_at - timedelta(days=rng.randint(1, 4))

    due_date = due_date.replace(hour=18, minute=0, second=0, microsecond=0)

    # Entregue no mesmo dia do prazo, mas depois das 18h, conta como no prazo.
    if due_date.date() == completed_at.date():
        due_date = due_date.replace(hour=23, minute=59)

    events = [
        _event(task_id, gestor_id, "created", None, "pending", created_at),
        _event(task_id, gestor_id, "status", "pending", "in_progress", started_at),
        _event(task_id, gestor_id, "status", "in_progress", "completed", completed_at),
    ]

    task = (
        task_id, client_id, gestor_id, gestor_id, COMPLETED_TITLES[task_type],
        "completed", rng.choice(("low", "medium", "medium", "high")),
        task_type, estimate, due_date, started_at, completed_at, created_at,
        completed_at,
    )

    return task, events


def seed(conn):
    rng = random.Random(42)
    now = datetime.now(APP_TZ)

    with conn.cursor() as cur:
        user_ids, client_ids = _demo_ids(cur)

        if user_ids or client_ids:
            print(
                "Já existem dados de demonstração. "
                "Rode com --remove antes de criar de novo."
            )
            return

        # ---------------- gestores ----------------
        gestor_ids = []

        for index, (name, capacity, _, _, _) in enumerate(GESTORES, start=1):
            gestor_id = uuid4()
            gestor_ids.append(gestor_id)

            cur.execute(
                """
                INSERT INTO users (
                    id, name, email, password_hash, role, is_active,
                    weekly_capacity_hours
                )
                VALUES (%s, %s, %s, %s, 'user', TRUE, %s)
                """,
                (
                    gestor_id,
                    name,
                    f"gestor{index}{DEMO_EMAIL_DOMAIN}",
                    # Senha aleatória descartada: ninguém entra com esta conta.
                    generate_password_hash(secrets.token_urlsafe(32)),
                    capacity,
                ),
            )

        # ---------------- clientes e tarefas ----------------
        tasks = []
        events = []
        clients_by_gestor = {index: [] for index in range(len(GESTORES))}

        for name, segment, gestor_index, open_tasks in CLIENTS:
            client_id = uuid4()
            gestor_id = gestor_ids[gestor_index]
            clients_by_gestor[gestor_index].append(client_id)

            cur.execute(
                """
                INSERT INTO clients (
                    id, name, segment, notes, status, is_active,
                    responsible_user_id
                )
                VALUES (%s, %s, %s, %s, 'active', TRUE, %s)
                """,
                (
                    client_id,
                    name,
                    segment,
                    f"{DEMO_NOTES_PREFIX} Cliente fictício criado pelo seed.",
                    gestor_id,
                ),
            )

            for spec in open_tasks:
                task, task_events = _build_open_task(
                    spec, client_id, gestor_id, now
                )
                tasks.append(task)
                events.extend(task_events)

        for gestor_index, gestor in enumerate(GESTORES):
            _, _, on_time_rate, per_week, quiet_weeks = gestor

            for week in range(quiet_weeks, 8):
                for _ in range(rng.randint(*per_week)):
                    task, task_events = _build_completed_task(
                        rng,
                        rng.choice(clients_by_gestor[gestor_index]),
                        gestor_ids[gestor_index],
                        on_time_rate,
                        week * 7 + rng.randint(1, 7),
                        now,
                    )
                    tasks.append(task)
                    events.extend(task_events)

        cur.executemany(
            """
            INSERT INTO tasks (
                id, client_id, created_by, assigned_to, title, status,
                priority, task_type, estimated_hours, due_date, started_at,
                completed_at, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            tasks,
        )

        cur.executemany(
            """
            INSERT INTO task_events (
                id, task_id, actor_id, event_type, old_value, new_value,
                created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            events,
        )

    conn.commit()

    open_count = sum(1 for task in tasks if task[5] != "completed")

    print(
        f"Criados: {len(GESTORES)} gestores, {len(CLIENTS)} clientes e "
        f"{len(tasks)} tarefas ({open_count} abertas, "
        f"{len(tasks) - open_count} concluídas)."
    )
    print("Para remover: python scripts/seed_demo.py --remove")


def main():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL não configurada.")

    with psycopg.connect(database_url) as conn:
        if "--remove" in sys.argv:
            remove(conn)
        else:
            seed(conn)


if __name__ == "__main__":
    main()
