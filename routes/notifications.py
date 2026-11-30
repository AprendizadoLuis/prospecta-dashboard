"""
Rotas de Notificações.

  /notificacoes                 a aba, com os alertas dos clientes do usuário
  /notificacoes/remover         tira uma notificação (ou todas) da lista
  /notificacoes/restaurar       volta a mostrar as removidas
  /notificacoes/tarefas/<id>    abre o aviso de tarefa (e marca como lido)
  /notificacoes/tarefas/lidas   marca todos os avisos de tarefa como lidos
  /notificacoes/tarefas/arquivar             arquiva um aviso, os lidos ou todos
  /notificacoes/tarefas/<id>/desarquivar     volta um aviso para a lista
  /api/notificacoes/contagem    o número que aparece no sino do menu

Os alertas dos clientes ficam em services/notification_service.py; os
avisos de tarefa (aprovações), em services/inbox_service.py.
"""

from flask import jsonify, redirect, render_template, request, url_for

from routes.permissions import current_user_id
from services.inbox_service import (
    archive_notifications,
    count_archived,
    count_unread,
    list_archived,
    list_inbox,
    mark_all_read,
    open_notification,
    unarchive_notification,
)
from services.notification_service import (
    PERIOD_DAYS,
    dismiss_notifications,
    get_notifications,
    restore_notifications,
)
from services.task_service import APP_TZ, is_uuid


def register_notification_routes(app, login_required):

    @app.route("/notificacoes")
    @login_required
    def notificacoes():
        try:
            data = get_notifications(current_user_id())
            error = None
        except Exception as exc:
            print(f"ERRO AO CARREGAR NOTIFICAÇÕES: {exc}")
            data = {
                "items": [],
                "counts": {"critical": 0, "warning": 0},
                "dismissed_count": 0,
                "synced_at": None,
                "is_stale": False,
            }
            error = "Não foi possível carregar as notificações. Tente novamente."

        # Avisos de tarefa com tratamento próprio: um erro na Meta não
        # esconde as aprovações, e vice-versa.
        show_archived = request.args.get("arquivadas") == "1"

        try:
            inbox = list_inbox(current_user_id())
            archived_total = count_archived(current_user_id())
            archived = (
                list_archived(current_user_id()) if show_archived else []
            )
        except Exception as exc:
            print(f"ERRO AO CARREGAR AVISOS DE TAREFAS: {exc}")
            inbox, archived, archived_total = [], [], 0

        synced_at = data["synced_at"]

        return render_template(
            "notificacoes.html",
            active_page="notificacoes",
            inbox=inbox,
            inbox_unread=sum(1 for item in inbox if not item["is_read"]),
            inbox_read=sum(1 for item in inbox if item["is_read"]),
            show_archived=show_archived,
            archived=archived,
            archived_total=archived_total,
            notifications=data["items"],
            counts=data["counts"],
            dismissed_count=data["dismissed_count"],
            period_days=PERIOD_DAYS,
            synced_at=synced_at.astimezone(APP_TZ) if synced_at else None,
            is_stale=data["is_stale"],
            error=error,
        )

    @app.route("/notificacoes/remover", methods=["POST"])
    @login_required
    def remover_notificacao():
        """
        Remove uma notificação (ou todas, com all=1) da lista de quem
        está logado. A lista chama pelo navegador, sem recarregar; sem
        JavaScript o formulário funciona do mesmo jeito.
        """
        wants_json = request.headers.get("X-Requested-With") == "fetch"
        user_id = current_user_id()

        try:
            if request.form.get("all") == "1":
                keys = [
                    (item["ad_account_id"], item["kind"])
                    for item in get_notifications(user_id)["items"]
                ]
            else:
                keys = [(
                    request.form.get("ad_account_id", "").strip(),
                    request.form.get("kind", "").strip(),
                )]

            removed = dismiss_notifications(user_id, keys)
        except Exception as exc:
            print(f"ERRO AO REMOVER NOTIFICAÇÃO: {exc}")
            removed = None

        if wants_json:
            if not removed:
                return jsonify({
                    "success": False,
                    "error": "Não foi possível remover a notificação.",
                }), 400 if removed == 0 else 500

            return jsonify({"success": True, "removed": removed})

        return redirect(url_for("notificacoes"))

    @app.route("/notificacoes/tarefas/<uuid:notification_id>")
    @login_required
    def abrir_aviso_tarefa(notification_id):
        try:
            task_id = open_notification(current_user_id(), notification_id)
        except Exception as exc:
            print(f"ERRO AO ABRIR AVISO DE TAREFA: {exc}")
            task_id = None

        if task_id:
            return redirect(url_for("editar_tarefa", task_id=task_id))

        return redirect(url_for("notificacoes"))

    @app.route("/notificacoes/tarefas/lidas", methods=["POST"])
    @login_required
    def marcar_avisos_lidos():
        try:
            mark_all_read(current_user_id())
        except Exception as exc:
            print(f"ERRO AO MARCAR AVISOS COMO LIDOS: {exc}")

        return redirect(url_for("notificacoes"))

    @app.route("/notificacoes/tarefas/arquivar", methods=["POST"])
    @login_required
    def arquivar_avisos():
        """
        Arquiva um aviso (notification_id) ou vários (scope=read|all).
        Pelo navegador responde JSON, para a lista não recarregar.
        """
        wants_json = request.headers.get("X-Requested-With") == "fetch"
        notification_id = request.form.get("notification_id", "").strip()
        scope = request.form.get("scope", "").strip()

        try:
            archived = archive_notifications(
                current_user_id(),
                notification_id=(
                    notification_id if is_uuid(notification_id) else None
                ),
                scope=scope if scope in ("read", "all") else None,
            )
        except Exception as exc:
            print(f"ERRO AO ARQUIVAR AVISOS: {exc}")
            archived = None

        if wants_json:
            if archived is None:
                return jsonify({
                    "success": False,
                    "error": "Não foi possível arquivar o aviso.",
                }), 500

            return jsonify({"success": True, "archived": archived})

        return redirect(url_for("notificacoes"))

    @app.route(
        "/notificacoes/tarefas/<uuid:notification_id>/desarquivar",
        methods=["POST"],
    )
    @login_required
    def desarquivar_aviso(notification_id):
        try:
            unarchive_notification(current_user_id(), notification_id)
        except Exception as exc:
            print(f"ERRO AO DESARQUIVAR AVISO: {exc}")

        return redirect(url_for("notificacoes", arquivadas="1"))

    @app.route("/notificacoes/restaurar", methods=["POST"])
    @login_required
    def restaurar_notificacoes():
        try:
            restore_notifications(current_user_id())
        except Exception as exc:
            print(f"ERRO AO RESTAURAR NOTIFICAÇÕES: {exc}")

        return redirect(url_for("notificacoes"))

    @app.route("/api/notificacoes/contagem")
    @login_required
    def api_contagem_notificacoes():
        # Cabeçalho que uma página de outro site não consegue enviar.
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"success": False, "error": "Forbidden"}), 403

        try:
            unread = count_unread(current_user_id())
        except Exception as exc:
            print(f"ERRO AO CONTAR AVISOS DE TAREFAS: {exc}")
            unread = 0

        try:
            counts = get_notifications(current_user_id())["counts"]
        except Exception as exc:
            print(f"ERRO AO CONTAR NOTIFICAÇÕES: {exc}")

            if not unread:
                return jsonify({"success": False}), 500

            counts = {"critical": 0, "warning": 0}

        return jsonify({
            "success": True,
            "total": counts["critical"] + counts["warning"] + unread,
            "tasks": unread,
            **counts,
        })
