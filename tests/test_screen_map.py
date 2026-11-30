"""
A árvore de telas (services/screen_map.py) é a única lista do campo
"Onde fica a tela?". Estes testes a mantêm presa às rotas e ao menu:
se uma rota sumir ou a sidebar/abas ganharem um link novo, falham.
"""

import re
from pathlib import Path

import pytest

import app as appmod
from services.screen_map import (
    OTHER,
    SCREEN_TREE,
    iter_screens,
    resolve_screen,
    top_menus,
    tree_for_js,
)

TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "components"
NAV_FILES = [
    "sidebar.html",
    "task_tabs.html",
    "overview_tabs.html",
    "client_tabs.html",
    "settings_tabs.html",
    "agenda_tabs.html",
]

# Links do menu que não são telas de onde alguém abriria um pedido.
NOT_SCREENS = {"static", "api_contagem_notificacoes"}


def tree_endpoints():
    return {node["endpoint"] for _, node in iter_screens() if node["endpoint"]}


def test_every_screen_points_to_an_existing_route():
    routes = {rule.endpoint for rule in appmod.app.url_map.iter_rules()}

    missing = sorted(tree_endpoints() - routes)

    assert missing == [], f"Telas com endpoint que não existe: {missing}"


@pytest.mark.parametrize("name", NAV_FILES)
def test_every_menu_and_tab_link_is_in_the_tree(name):
    source = (TEMPLATES / name).read_text(encoding="utf-8")
    linked = set(re.findall(r"url_for\(\s*['\"]([a-z_]+)['\"]", source))

    missing = sorted(linked - NOT_SCREENS - tree_endpoints())

    assert missing == [], (
        f"{name} tem link para {missing}, que não está em services/screen_map.py"
    )


def test_keys_are_unique_among_siblings_and_never_other():
    def check(nodes):
        keys = [node["key"] for node in nodes]
        assert len(keys) == len(set(keys))
        assert OTHER not in keys
        assert all("." not in key for key in keys)
        for node in nodes:
            check(node["children"])

    check(SCREEN_TREE)


def test_full_path_from_the_tree():
    assert resolve_screen("tarefas.lista.minhas") == {
        "key": "tarefas.lista.minhas",
        "menu": "tarefas",
        "path": "Tarefas > Lista > Minhas tarefas",
        "note": None,
    }


def test_stopping_at_a_middle_level_is_fine():
    assert resolve_screen("tarefas")["path"] == "Tarefas"
    assert resolve_screen("tarefas.recorrentes")["path"] == "Tarefas > Recorrentes"


def test_other_with_free_text():
    screen = resolve_screen("tarefas.outro", "  o pop-up   de salvar  ")

    assert screen == {
        "key": "tarefas.outro",
        "menu": "tarefas",
        "path": "Tarefas > Outro / não sei: o pop-up de salvar",
        "note": "o pop-up de salvar",
    }


def test_other_at_the_top_level():
    screen = resolve_screen("outro")

    assert screen["menu"] == "outro"
    assert screen["path"] == "Outro / não sei"


def test_note_is_dropped_when_not_other():
    assert resolve_screen("tarefas", "texto")["note"] is None


def test_no_screen_chosen():
    assert resolve_screen("") is None
    assert resolve_screen(None) is None


@pytest.mark.parametrize("key", [
    "nada", "tarefas.nada", "outro.tarefas", "tarefas.outro.outro", ".tarefas",
])
def test_unknown_keys_are_rejected(key):
    with pytest.raises(ValueError):
        resolve_screen(key)


def test_filter_options_are_the_top_menus_plus_other():
    keys = [key for key, _ in top_menus()]

    assert keys[:-1] == [node["key"] for node in SCREEN_TREE]
    assert keys[-1] == OTHER


def test_js_tree_has_no_endpoints():
    assert "endpoint" not in str(tree_for_js())
