"""Otimizações de desempenho: pool de conexões, templates e cache dos estáticos."""

from unittest.mock import MagicMock

import app as appmod
from services import auth_service


# ------------------------------------------------------------
# Conexão emprestada do pool
# ------------------------------------------------------------

def pooled(conn):
    pool = MagicMock()
    pool.getconn.return_value = conn
    return auth_service._PooledConnection(pool), pool


def test_with_block_commits_and_returns_to_pool():
    conn = MagicMock(closed=False)
    wrapper, pool = pooled(conn)

    with wrapper as active:
        active.execute("SELECT 1")

    conn.execute.assert_called_once_with("SELECT 1")
    conn.commit.assert_called_once()
    conn.rollback.assert_not_called()
    pool.putconn.assert_called_once_with(conn)


def test_error_rolls_back_and_still_returns_to_pool():
    conn = MagicMock(closed=False)
    wrapper, pool = pooled(conn)

    try:
        with wrapper:
            raise ValueError("falhou")
    except ValueError:
        pass

    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    pool.putconn.assert_called_once_with(conn)


def test_close_returns_only_once():
    conn = MagicMock(closed=False)
    wrapper, pool = pooled(conn)

    wrapper.close()
    wrapper.close()

    pool.putconn.assert_called_once_with(conn)


def test_recently_used_connection_is_not_checked_again(monkeypatch):
    conn = MagicMock()
    checks = []
    monkeypatch.setattr(
        auth_service.ConnectionPool, "check_connection", staticmethod(checks.append)
    )

    auth_service._returned_at.pop(id(conn), None)
    auth_service._check_if_idle(conn)              # nunca usada: confere
    auth_service._returned_at[id(conn)] = auth_service.time.monotonic()
    auth_service._check_if_idle(conn)              # acabou de voltar: não confere

    assert checks == [conn]


# ------------------------------------------------------------
# Templates sem recuo
# ------------------------------------------------------------

def test_template_indentation_is_removed_but_lines_are_kept():
    loader = appmod.app.jinja_loader
    source, _, _ = loader.get_source(appmod.app.jinja_env, "components/task_tabs.html")

    lines = source.split("\n")

    assert all(line == line.lstrip() for line in lines)
    assert all(line.strip() for line in lines)
    assert "Recorrentes" in source


def test_data_keeps_its_own_spacing():
    with appmod.app.test_request_context():
        template = appmod.app.jinja_env.from_string("<p>\n    {{ text }}\n</p>")
        rendered = template.render(text="linha 1\n    recuo do usuário")

    assert "    recuo do usuário" in rendered


# ------------------------------------------------------------
# Cache dos arquivos estáticos
# ------------------------------------------------------------

def test_versioned_static_is_cached_for_a_year():
    client = appmod.app.test_client()

    with appmod.app.test_request_context():
        url = appmod.url_for("static", filename="js/tasks_list.js")

    response = client.get(url)

    assert "?v=" in url
    assert "max-age=31536000" in response.headers["Cache-Control"]
    assert "immutable" in response.headers["Cache-Control"]


def test_static_without_version_is_not_cached_long():
    response = appmod.app.test_client().get("/static/js/tasks_list.js")

    assert "31536000" not in response.headers.get("Cache-Control", "")
