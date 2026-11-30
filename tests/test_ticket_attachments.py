"""Anexos de tickets: validação dos arquivos e as rotas do formulário."""

import io
from unittest.mock import patch

import pytest
from werkzeug.datastructures import MultiDict

import app as appmod
import routes.tickets as rt
from services.ticket_attachment_service import (
    MAX_ATTACHMENTS,
    MAX_FILE_BYTES,
    clean_file_name,
    read_attachment_ids,
    sniff_type,
    validate_upload,
)
from services.ticket_service import read_ticket_form, validate_ticket

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 64

ME = "11111111-1111-1111-1111-111111111111"
OTHER_USER = "22222222-2222-2222-2222-222222222222"
A1 = "aaaaaaaa-0000-0000-0000-000000000001"
A2 = "aaaaaaaa-0000-0000-0000-000000000002"
TICKET = "bbbbbbbb-0000-0000-0000-000000000001"
FETCH = {"X-Requested-With": "fetch"}


# ------------------------------------------------------------
# VALIDAÇÃO
# ------------------------------------------------------------

@pytest.mark.parametrize("data, expected", [
    (PNG, "image/png"),
    (JPEG, "image/jpeg"),
    (b"GIF89a" + b"\x00" * 10, "image/gif"),
    (WEBP, "image/webp"),
    (PDF, "application/pdf"),
    (b"<svg xmlns=...>", None),
    (b"MZ\x90\x00", None),
])
def test_type_comes_from_the_content(data, expected):
    assert sniff_type(data[:16]) == expected


def test_executable_renamed_to_png_is_rejected():
    _, _, error = validate_upload(b"MZ\x90\x00" * 10, "print.png")

    assert error == "Envie imagens (PNG, JPG, GIF ou WebP) ou PDF."


def test_file_over_the_limit_is_rejected():
    _, _, error = validate_upload(PNG + b"\x00" * MAX_FILE_BYTES, "grande.png")

    assert "passa de 4 MB" in error


def test_empty_file_is_rejected():
    assert validate_upload(b"", "x.png")[2] == "O arquivo está vazio."


def test_valid_upload():
    assert validate_upload(PDF, "manual.pdf") == (
        "application/pdf", "manual.pdf", None
    )


@pytest.mark.parametrize("name, content_type, expected", [
    ("C:\\Users\\x\\Tela 1.PNG", "image/png", "Tela 1.PNG"),
    ("foto.jpeg", "image/jpeg", "foto.jpeg"),
    ("print", "image/png", "print.png"),
    ("relatorio.png", "application/pdf", "relatorio.png.pdf"),
    ("", "image/webp", "print.webp"),
    ("../../etc/passwd", "image/png", "passwd.png"),
])
def test_display_name(name, content_type, expected):
    assert clean_file_name(name, content_type) == expected


def test_attachment_ids_are_cleaned_and_capped():
    ids = [f"aaaaaaaa-0000-0000-0000-{i:012d}" for i in range(15)]
    form = MultiDict(
        [("attachment_ids", A1), ("attachment_ids", "lixo"), ("attachment_ids", A1)]
        + [("attachment_ids", item) for item in ids]
    )

    result = read_attachment_ids(form)

    assert result[0] == A1
    assert "lixo" not in result
    assert result.count(A1) == 1
    assert len(result) == MAX_ATTACHMENTS


def test_form_reads_screen_and_attachments():
    data = read_ticket_form(MultiDict({
        "title": "Filtro some", "description": "Ao aprovar.", "kind": "bug",
        "urgency": "alta", "screen_key": "tarefas.lista.minhas",
        "attachment_ids": A1,
    }))

    assert data["screen"]["path"] == "Tarefas > Lista > Minhas tarefas"
    assert data["attachment_ids"] == [A1]
    assert validate_ticket(data) is None


def test_unknown_screen_asks_to_choose_again():
    data = read_ticket_form(MultiDict({
        "title": "x", "description": "y", "kind": "bug", "urgency": "alta",
        "screen_key": "tela.que.sumiu",
    }))

    assert "Escolha a tela de novo" in validate_ticket(data)


def test_both_fields_are_optional():
    data = read_ticket_form(MultiDict({
        "title": "x", "description": "y", "kind": "bug", "urgency": "alta",
    }))

    assert data["screen"] is None
    assert data["attachment_ids"] == []
    assert validate_ticket(data) is None


# ------------------------------------------------------------
# ROTAS
# ------------------------------------------------------------

@pytest.fixture
def client():
    client = appmod.app.test_client()

    with client.session_transaction() as session:
        session["user_id"] = ME
        session["user_role"] = "user"
        session["user_name"] = "Luiz"

    return client


def attachment(**overrides):
    data = {
        "id": A1, "ticket_id": None, "file_name": "print.png",
        "content_type": "image/png", "size_bytes": 2048, "is_image": True,
        "uploaded_by": ME, "storage_path": f"tickets/{A1}.png",
        "created_at": None,
    }
    data.update(overrides)
    return data


def test_upload_saves_and_answers_with_the_attachment(client):
    with patch.object(rt, "save_upload", return_value=attachment()) as save:
        response = client.post(
            "/tickets/anexos",
            data={"file": (io.BytesIO(PNG), "image.png")},
            headers=FETCH,
        )

    assert response.status_code == 200
    assert response.get_json()["attachment"] == {
        "id": A1, "name": "print.png", "size": "2 KB", "is_image": True,
        "url": f"/tickets/anexos/{A1}",
    }
    content_type, name, user = save.call_args.args[1:]
    assert (content_type, name, user) == ("image/png", "image.png", ME)


def test_upload_rejects_wrong_type_without_touching_storage(client):
    with patch.object(rt, "save_upload") as save:
        response = client.post(
            "/tickets/anexos",
            data={"file": (io.BytesIO(b"<html>"), "print.png")},
            headers=FETCH,
        )

    assert response.status_code == 400
    save.assert_not_called()


def test_upload_needs_the_fetch_header(client):
    response = client.post(
        "/tickets/anexos", data={"file": (io.BytesIO(PNG), "a.png")}
    )

    assert response.status_code == 403


def test_open_redirects_to_a_temporary_link(client):
    saved = attachment(ticket_id=TICKET)

    with patch.object(rt, "get_attachment", return_value=saved), \
         patch.object(rt, "attachment_url", return_value="https://storage/x?token=1"):
        response = client.get(f"/tickets/anexos/{A1}")

    assert response.status_code == 302
    assert response.headers["Location"] == "https://storage/x?token=1"


def test_someone_elses_pending_upload_is_hidden(client):
    with patch.object(rt, "get_attachment", return_value=attachment(
        uploaded_by=OTHER_USER
    )), patch.object(rt, "attachment_url") as sign:
        response = client.get(f"/tickets/anexos/{A1}")

    assert response.status_code == 404
    sign.assert_not_called()


def test_create_saves_screen_and_attachments(client):
    with patch.object(rt, "create_ticket", return_value=TICKET) as create:
        response = client.post("/tickets/novo", data=MultiDict([
            ("title", "Filtro some"), ("description", "Ao aprovar."),
            ("kind", "bug"), ("urgency", "alta"),
            ("screen_key", "tarefas.outro"), ("screen_note", "popup"),
            ("attachment_ids", A2), ("attachment_ids", A1),
        ]))

    assert response.status_code == 302
    data, author = create.call_args.args
    assert author == ME
    assert data["screen"]["path"] == "Tarefas > Outro / não sei: popup"
    assert data["attachment_ids"] == [A2, A1]


def test_error_keeps_the_uploaded_prints_in_the_form(client):
    with patch.object(rt, "list_pending", return_value=[attachment()]), \
         patch.object(rt, "create_ticket") as create:
        response = client.post("/tickets/novo", data=MultiDict([
            ("title", ""), ("description", "x"), ("kind", "bug"),
            ("urgency", "alta"), ("screen_key", "tarefas.lista"),
            ("attachment_ids", A1),
        ]))

    html = response.get_data(as_text=True)
    assert response.status_code == 400
    create.assert_not_called()
    assert f"/tickets/anexos/{A1}" in html
    assert 'data-screen-key="tarefas.lista"' in html


def test_list_filters_by_main_menu(client):
    with patch.object(rt, "list_tickets", return_value=[]) as listing, \
         patch.object(rt, "count_by_tab", return_value=dict.fromkeys(rt.TABS, 0)):
        client.get("/tickets?aba=novos&menu=tarefas")
        client.get("/tickets?menu=inventado")

    assert listing.call_args_list[0].args == ("novos", ME, "tarefas")
    assert listing.call_args_list[1].args[2] is None
