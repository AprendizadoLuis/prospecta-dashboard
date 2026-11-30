"""Descrição em rich text e links clicáveis (services/rich_text.py)."""

from unittest.mock import patch

import pytest

import app as appmod
import routes.tasks as rt
from services import rich_text as rich

IMAGE = "/tarefas/imagens/11111111-1111-1111-1111-111111111111"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def test_sanitize_keeps_formatting_and_own_images():
    html = (
        f'<p><strong>Oi</strong> <a href="https://a.com">a</a></p>'
        f'<ol><li data-list="bullet">um</li></ol><img src="{IMAGE}">'
    )
    clean = rich.sanitize_html(html)

    assert "<strong>Oi</strong>" in clean
    assert 'target="_blank"' in clean and 'rel="noopener noreferrer"' in clean
    assert 'data-list="bullet"' in clean
    assert f'src="{IMAGE}"' in clean


@pytest.mark.parametrize("dirty", [
    '<p onclick="x()">a</p>',
    "<script>alert(1)</script>",
    '<a href="javascript:alert(1)">x</a>',
    '<img src="https://fora.com/x.png">',
    '<img src="data:image/png;base64,AAAA">',
    '<iframe src="https://x"></iframe>',
    '<li data-list="<script>">a</li>',
])
def test_sanitize_drops_dangerous_things(dirty):
    clean = rich.sanitize_html(dirty)

    for bad in ("onclick", "<script", "javascript:", "fora.com", "data:", "<iframe"):
        assert bad not in clean


def test_clean_description():
    assert rich.clean_description("  ") is None
    assert rich.clean_description("<p><br></p>") is None
    assert rich.clean_description("texto simples") == "texto simples"
    assert rich.clean_description(f'<p><img src="{IMAGE}"></p>') is not None
    assert rich.clean_description("<p>a</p><script>x</script>") == "<p>a</p>"


def test_old_plain_descriptions_become_paragraphs_with_links():
    html = rich.render_description("Veja https://site.com/a.\n\nOutro <b>")

    assert html.count("<p>") == 2
    assert '<a href="https://site.com/a" target="_blank"' in html
    assert "&lt;b&gt;" in html


def test_plain_text_for_previews():
    assert rich.plain_text("<p>Um</p><p>dois &amp; três</p>") == "Um dois & três"
    assert rich.plain_text("sem html") == "sem html"
    assert rich.plain_text(None) == ""


def test_linkify_escapes_and_keeps_punctuation_out():
    html = str(rich.linkify("<b> ver www.x.com, ok"))

    assert html.startswith("&lt;b&gt;")
    assert '<a href="https://www.x.com"' in html
    assert "</a>, ok" in html


# ---------- rotas

@pytest.fixture
def client():
    c = appmod.app.test_client()
    with c.session_transaction() as session:
        session["user_id"] = "22222222-2222-2222-2222-222222222222"
        session["user_role"] = "user"
        session["user_name"] = "Teste"
    return c


def test_image_upload_needs_fetch(client):
    assert client.post("/tarefas/imagens").status_code == 403


def test_image_upload_refuses_other_types(client):
    from io import BytesIO

    response = client.post(
        "/tarefas/imagens",
        data={"file": (BytesIO(b"%PDF-1.4 xxxxxxxx"), "a.pdf")},
        headers={"X-Requested-With": "fetch"},
    )

    assert response.status_code == 400
    assert "PNG" in response.get_json()["error"]


def test_image_upload_returns_the_app_url(client):
    from io import BytesIO

    image_id = "11111111-1111-1111-1111-111111111111"

    with patch.object(rt, "save_image", return_value=image_id):
        response = client.post(
            "/tarefas/imagens",
            data={"file": (BytesIO(PNG), "print.png")},
            headers={"X-Requested-With": "fetch"},
        )

    assert response.get_json() == {"ok": True, "url": IMAGE}


def test_image_open_redirects_to_a_signed_link(client):
    with patch.object(rt, "get_image_path", return_value="tasks/x.png"), \
         patch.object(rt, "image_url", return_value="https://storage/x?token=1"):
        response = client.get(IMAGE)

    assert response.status_code == 302
    assert response.headers["Location"] == "https://storage/x?token=1"


def test_image_open_unknown(client):
    with patch.object(rt, "get_image_path", return_value=None):
        assert client.get(IMAGE).status_code == 404
