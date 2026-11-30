"""
Rotas do Log de otimizações (aba "Log" do cliente).

  /clientes/<id>/log                    linha do tempo e formulário
  /clientes/<id>/log/<log_id>           editar
  /clientes/<id>/log/<log_id>/excluir   excluir
"""

from datetime import datetime

from flask import redirect, render_template, request, url_for

from routes.permissions import current_user_id
from services.client_service import get_client
from services.optimization_log_service import (
    CATEGORIES,
    HYPOTHESIS_REQUIRED,
    LEVELS,
    create_log,
    delete_log,
    get_log,
    group_by_day,
    list_client_ad_accounts,
    list_log_authors,
    list_logs,
    parse_filter_date,
    read_log_form,
    update_log,
    validate_log,
)
from services.task_service import APP_TZ, get_task, is_uuid


def _filters():
    """Filtros da linha do tempo, lidos da URL."""
    category = request.args.get("categoria", "").strip()
    author = request.args.get("autor", "").strip()

    return {
        "category": category if category in CATEGORIES else None,
        "author_id": author if is_uuid(author) else None,
        "since": parse_filter_date(request.args.get("de")),
        "until": parse_filter_date(request.args.get("ate")),
    }


def _filter_query(filters):
    """Os mesmos filtros como parâmetros de URL, para manter ao salvar."""
    return {
        "categoria": filters["category"],
        "autor": filters["author_id"],
        "de": filters["since"].isoformat() if filters["since"] else None,
        "ate": filters["until"].isoformat() if filters["until"] else None,
    }


def _blank_form(accounts, now):
    return {
        # Com uma conta só, ela já vem escolhida.
        "ad_account_id": accounts[0]["id"] if len(accounts) == 1 else None,
        "occurred_at_input": now.strftime("%Y-%m-%dT%H:%M"),
        "level": "account",
        "entity_name": None,
        "category": "",
        "change_summary": None,
        "before_value": None,
        "after_value": None,
        "hypothesis": None,
        "client_visible": False,
        "task_id": None,
        "task_title": None,
    }


def _render(client, form=None, form_mode=None, form_error=None,
            editing_id=None, status=200):
    """
    Monta a aba Log. Com form_mode ("new" ou "edit") a página abre com o
    formulário à mostra, já com os valores de `form`.
    """
    filters = _filters()
    error = None

    try:
        logs = list_logs(
            client["id"],
            category=filters["category"],
            author_id=filters["author_id"],
            since=filters["since"],
            until=filters["until"],
        )
        accounts = list_client_ad_accounts(client["id"])
        authors = list_log_authors(client["id"])

    except Exception as exc:
        print(f"ERRO AO CARREGAR O LOG DE OTIMIZAÇÕES: {exc}")
        logs = []
        accounts = []
        authors = []
        error = "Não foi possível carregar o log. Tente novamente."

    return render_template(
        "cliente_log.html",
        active_page="clientes",
        client_tab="log",
        client=client,
        day_groups=group_by_day(logs),
        total_logs=len(logs),
        filters=filters,
        filter_query=_filter_query(filters),
        has_filters=any(filters.values()),
        accounts=accounts,
        authors=authors,
        categories=CATEGORIES,
        levels=LEVELS,
        hypothesis_required=HYPOTHESIS_REQUIRED,
        form=form or _blank_form(accounts, datetime.now(APP_TZ)),
        form_mode=form_mode,
        form_error=form_error,
        editing_id=editing_id,
        message=request.args.get("message"),
        error=error,
    ), status


def _form_from_post(data):
    """Devolve ao formulário o que a pessoa digitou, depois de um erro."""
    return {
        **data,
        "occurred_at_input": request.form.get("occurred_at", ""),
        "task_title": None,
    }


def register_optimization_log_routes(app, login_required):

    def _client_or_redirect(client_id):
        client = get_client(client_id)

        if not client:
            return None, redirect(
                url_for("clientes", message="Cliente não encontrado.")
            )

        return client, None

    def _back(client_id, message):
        filters = _filters()

        return redirect(url_for(
            "cliente_log",
            client_id=client_id,
            message=message,
            **_filter_query(filters),
        ))

    @app.route("/clientes/<uuid:client_id>/log", methods=["GET", "POST"])
    @login_required
    def cliente_log(client_id):
        client, response = _client_or_redirect(client_id)

        if response:
            return response

        # ---------------- criar ----------------
        if request.method == "POST":
            data = read_log_form(request.form)
            accounts = list_client_ad_accounts(client["id"])

            error = validate_log(
                data,
                {account["id"] for account in accounts},
                datetime.now(APP_TZ),
            )

            # A tarefa de origem precisa ser deste cliente.
            if not error and data["task_id"]:
                task = get_task(data["task_id"])

                if not task or task["client_id"] != client["id"]:
                    data["task_id"] = None

            if error:
                return _render(
                    client,
                    form=_form_from_post(data),
                    form_mode="new",
                    form_error=error,
                    status=400,
                )

            create_log(client["id"], data, current_user_id())

            return _back(client_id, "Mudança registrada no log.")

        # ---------------- abrir formulário já preenchido ----------------
        accounts = list_client_ad_accounts(client["id"])
        form = _blank_form(accounts, datetime.now(APP_TZ))

        edit_id = request.args.get("editar", "")

        if is_uuid(edit_id):
            log = get_log(edit_id)

            if log and log["client_id"] == client["id"]:
                return _render(
                    client, form=log, form_mode="edit", editing_id=log["id"]
                )

        task_id = request.args.get("tarefa", "")

        if is_uuid(task_id):
            task = get_task(task_id)

            # Atalho vindo de uma tarefa de otimização concluída.
            if task and task["client_id"] == client["id"]:
                form.update({
                    "task_id": task["id"],
                    "task_title": task["title"],
                    "change_summary": task["title"][:200],
                })

                return _render(client, form=form, form_mode="new")

        if request.args.get("novo"):
            return _render(client, form=form, form_mode="new")

        return _render(client)

    @app.route(
        "/clientes/<uuid:client_id>/log/<uuid:log_id>", methods=["POST"]
    )
    @login_required
    def editar_log_otimizacao(client_id, log_id):
        client, response = _client_or_redirect(client_id)

        if response:
            return response

        log = get_log(log_id)

        if not log or log["client_id"] != client["id"]:
            return _back(client_id, "Registro não encontrado.")

        data = read_log_form(request.form)
        accounts = list_client_ad_accounts(client["id"])

        error = validate_log(
            data,
            # Uma conta que saiu da seleção continua válida no registro antigo.
            {account["id"] for account in accounts} | {log["ad_account_id"]},
            datetime.now(APP_TZ),
        )

        if error:
            return _render(
                client,
                form={**_form_from_post(data), "task_title": log["task_title"]},
                form_mode="edit",
                form_error=error,
                editing_id=log["id"],
                status=400,
            )

        update_log(log["id"], data)

        return _back(client_id, "Registro atualizado.")

    @app.route(
        "/clientes/<uuid:client_id>/log/<uuid:log_id>/excluir",
        methods=["POST"],
    )
    @login_required
    def excluir_log_otimizacao(client_id, log_id):
        client, response = _client_or_redirect(client_id)

        if response:
            return response

        log = get_log(log_id)

        if not log or log["client_id"] != client["id"]:
            return _back(client_id, "Registro não encontrado.")

        delete_log(log["id"])

        return _back(client_id, "Registro excluído.")
