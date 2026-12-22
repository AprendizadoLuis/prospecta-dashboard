"""
Módulo de Social Media (services/social_service.py e social_planning.py).

Duas abas:

  /social/cronogramas                       aba Cronogramas: Kanban das
                                            etapas, Calendário (dia de
                                            desenvolvimento), Lista e Fila
                                            de aprovação (?visao=)
  /social                                   aba Conteúdos: Kanban,
                                            Calendário, Lista (por data) e
                                            Fila de aprovação das peças

  /social/cronogramas/novo                  escolhe cliente e mês e vai
                                            para o "Gerar mês"
  /social/cronogramas/<id>                  tela do cronograma (posts,
                                            feed, detalhes e histórico)
  /social/cronogramas/<id>/mover            mudar a etapa
  /social/cronogramas/<id>/dia              mudar o dia de desenvolvimento
  /social/cronogramas/<id>/tarefas          criar a tarefa do cronograma
  /social/cronogramas/<id>/excluir
  /social/pecas/nova                        nova peça avulsa
  /social/pecas/<id>                        ver/editar a peça
  /social/pecas/<id>/mover                  mudar a etapa (Kanban, botões)
  /social/pecas/<id>/reprovar               reprovação interna
  /social/pecas/<id>/remarcar               arrastar no calendário
  /social/pecas/<id>/excluir
  /social/configuracoes                     aprovador e prazo de aprovação
  /clientes/<id>/social                     aba Social media do cliente
  /clientes/<id>/social/gerar               "Gerar mês" (Novo cronograma)
  /clientes/<id>/social/aprovacao           prazo de aprovação do cliente

A aprovação automática (sem resposta do cliente em N dias úteis) roda
ao abrir as telas do módulo e na rotina diária (/api/cron/...).
"""

import re
from datetime import timedelta

from flask import jsonify, redirect, render_template, request, url_for

from routes.permissions import can_manage_team, current_role, current_user_id
from services import social_planning as sp
from services import social_service as ss
from services.client_service import get_client, list_clients
from services.user_service import list_active_users

VIEWS = {
    "lista": ("Lista", "bi-list-ul"),
    "calendario": ("Calendário", "bi-calendar3"),
    "kanban": ("Kanban", "bi-kanban"),
    "aprovacao": ("Fila de aprovação", "bi-hourglass-split"),
}

CALENDAR_VIEWS = {
    "kanban": ("Kanban", "bi-kanban"),
    "calendario": ("Calendário", "bi-calendar3"),
    "lista": ("Lista", "bi-list-ul"),
    "aprovacao": ("Fila de aprovação", "bi-hourglass-split"),
}

_SAFE_NEXT = re.compile(r"^/(social|clientes/[0-9a-f-]{36}/social)([/?#].*)?$")


def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch"


def _next_url(default):
    value = request.values.get("next") or ""
    return value if _SAFE_NEXT.match(value) else default


def _filters_from_request():
    args = request.args
    period = args.get("periodo") or ""
    month = ss.parse_competence(args.get("mes"))

    if period not in ss.PERIODS and not month:
        period = "current"

    return {
        "client_id": args.get("cliente") or "",
        "owner_id": args.get("responsavel") or "",
        "format": args.get("formato") or "",
        "status": args.get("status") or "",
        "period": period if not month else "",
        "month": month,
    }


def _query_args(filters, **overrides):
    """Parâmetros da URL para os links (abas, atalhos, navegação)."""
    args = {
        "cliente": filters.get("client_id") or None,
        "responsavel": filters.get("owner_id") or None,
        "formato": filters.get("format") or None,
        "status": filters.get("status") or None,
        "periodo": filters.get("period") or None,
        "mes": filters["month"].strftime("%Y-%m") if filters.get("month") else None,
    }
    args.update(overrides)
    return {key: value for key, value in args.items() if value}


def _service_filters(filters):
    result = {
        "client_id": filters["client_id"],
        "owner_id": filters["owner_id"],
        "format": filters["format"],
        "status": filters["status"],
        "period": filters["period"],
    }

    if filters["month"]:
        result["start"] = filters["month"]
        result["end"] = ss.month_end(filters["month"])

    return result


def _shown_month(filters):
    """Mês exibido no Calendário e na Grade."""
    if filters["month"]:
        return filters["month"]

    start, _ = ss.period_range(filters["period"] or "current")
    return start or ss.month_start(ss.now_local().date())


def _people_and_clients(social_only=False):
    """Usuários ativos e clientes ativos; com social_only, só os clientes
    que têm Social media contratado no cadastro."""
    users = list_active_users()
    if social_only:
        return users, ss.social_clients()
    clients = [c for c in list_clients() if c.get("is_active") is not False]
    return users, clients


def _other_clients(social):
    """Clientes ativos sem Social media contratado (para cronograma avulso)."""
    social_ids = {c["id"] for c in social}
    return [
        c
        for c in list_clients()
        if c.get("is_active") is not False and str(c["id"]) not in social_ids
    ]


def _collab_clients():
    """Clientes para marcar collab: ativos e em rascunho (ex.: Espaço Tanaka)."""
    return [
        c
        for c in list_clients()
        if c.get("is_active") is not False or c.get("status") == "draft"
    ]


def _valid_user_ids(users):
    return {user["id"] for user in users}


def _auto_approve():
    """
    Aprovação automática e rotina mensal dos cronogramas antes de
    mostrar as telas (falha não derruba).
    """
    try:
        ss.apply_auto_approvals()
    except Exception as exc:  # noqa: BLE001
        print(f"ERRO APROVAÇÃO AUTOMÁTICA SOCIAL: {exc}")
    try:
        sp.run_calendar_routine()
    except Exception as exc:  # noqa: BLE001
        print(f"ERRO NA ROTINA DE CRONOGRAMAS: {exc}")


def _calendar_filters_from_request():
    args = request.args
    month = ss.parse_competence(args.get("mes"))
    period = args.get("periodo")
    if period not in ss.CALENDAR_PERIODS:
        period = ss.DEFAULT_CALENDAR_PERIOD
    return {
        "client_id": args.get("cliente") or "",
        "owner_id": args.get("responsavel") or "",
        "month": month,
        "period": None if month else period,
        "late": args.get("atrasados") == "1",
    }


def _calendar_query_args(filters, **overrides):
    args = {
        "cliente": filters.get("client_id") or None,
        "responsavel": filters.get("owner_id") or None,
        "mes": filters["month"].strftime("%Y-%m") if filters.get("month") else None,
        "periodo": filters["period"]
        if filters.get("period") not in (None, ss.DEFAULT_CALENDAR_PERIOD)
        else None,
        "atrasados": "1" if filters.get("late") else None,
    }
    args.update(overrides)
    return {key: value for key, value in args.items() if value}


def register_social_routes(app, login_required):
    @app.context_processor
    def inject_social_helpers():
        return {
            "social_statuses": ss.POST_STATUSES,
            "social_status_colors": ss.POST_STATUS_COLORS,
            "social_calendar_statuses": ss.CALENDAR_STATUSES,
            "social_calendar_colors": ss.CALENDAR_STATUS_COLORS,
            "social_milestones": ss.MILESTONES,
            "social_formats": ss.FORMATS,
            "social_format_icons": ss.FORMAT_ICONS,
            # Chat: destacar as próprias mensagens e liberar o apagar.
            "chat_user_id": current_user_id(),
            "chat_role": current_role(),
        }

    # ========================================================
    # ABA CRONOGRAMAS
    # ========================================================

    @app.route("/social/cronogramas")
    @login_required
    def cronogramas_social():
        _auto_approve()
        view = request.args.get("visao") or "kanban"
        if view not in CALENDAR_VIEWS:
            view = "kanban"

        filters = _calendar_filters_from_request()
        users, clients = _people_and_clients(social_only=True)
        today = ss.now_local().date()
        current = ss.month_start(today)
        base = {
            "client_id": filters["client_id"],
            "owner_id": filters["owner_id"],
            "late": filters["late"],
        }
        context = {}

        def by_period():
            # Mês escolhido no campo de mês vale mais do que o período.
            if filters["month"]:
                return ss.list_calendars(competences=[filters["month"]], **base)
            return ss.filter_calendar_period(
                ss.list_calendars(**base), filters["period"], today
            )

        if view == "kanban":
            calendars = by_period()
            context["columns"] = ss.calendar_kanban(calendars)
            context["calendar_total"] = len(calendars)

        elif view == "calendario":
            shown = filters["month"] or current
            weeks = ss.month_grid(shown)
            calendars = ss.list_calendars(
                develop_from=weeks[0][0], develop_to=weeks[-1][-1], **base
            )
            by_day = {}
            for calendar in calendars:
                by_day.setdefault(calendar["develop_on"], []).append(calendar)
            undated = [
                c
                for c in ss.list_calendars(since=ss.add_months(current, -1), **base)
                if not c["develop_on"] and not c["approved"]
            ]
            context.update(
                weeks=weeks,
                by_day=by_day,
                undated=undated,
                shown_month=shown,
                shown_month_name=ss.competence_name(shown),
                prev_month=ss.add_months(shown, -1).strftime("%Y-%m"),
                next_month=ss.add_months(shown, 1).strftime("%Y-%m"),
            )

        elif view == "lista":
            context["calendars"] = by_period()

        else:
            context["queue"] = ss.calendar_approval_queue(
                client_id=filters["client_id"], owner_id=filters["owner_id"]
            )

        return render_template(
            "social/calendars.html",
            active_page="social",
            tab="cronogramas",
            view=view,
            views=CALENDAR_VIEWS,
            periods=ss.CALENDAR_PERIODS,
            filters=filters,
            query_args=lambda **o: _calendar_query_args(filters, **o),
            users=users,
            clients=clients,
            other_clients=_other_clients(clients),
            month_choices=sp.first_competence_choices(),
            can_edit=ss.can_edit(current_role()),
            can_configure=can_manage_team(),
            current_user_id=current_user_id(),
            today=today,
            message=request.args.get("message"),
            error=request.args.get("error"),
            **context,
        )

    @app.route("/social/cronogramas/novo")
    @login_required
    def novo_cronograma_social():
        # "Outros clientes" (sem Social contratado, ex.: posts de brinde)
        # vem num campo à parte e vale mais quando foi escolhido.
        client_id = (
            request.args.get("cliente_outro") or request.args.get("cliente") or ""
        )
        month = ss.parse_competence(request.args.get("mes"))
        if not ss._uuid_or_none(client_id) or not get_client(client_id):
            return redirect(
                url_for("cronogramas_social", error="Escolha o cliente do cronograma.")
            )
        return redirect(
            url_for(
                "gerar_mes_social",
                client_id=client_id,
                mes=month.strftime("%Y-%m") if month else None,
            )
        )

    # ========================================================
    # VISÕES
    # ========================================================

    @app.route("/social")
    @login_required
    def social():
        _auto_approve()
        view = request.args.get("visao") or "lista"
        if view not in VIEWS:
            view = "lista"

        filters = _filters_from_request()
        users, clients = _people_and_clients(social_only=True)
        service_filters = _service_filters(filters)
        context = {}

        if view == "calendario":
            shown = _shown_month(filters)
            # Semanas completas: pega também a ponta do mês vizinho.
            month_filters = {
                **service_filters,
                "period": "",
                "start": shown - timedelta(days=7),
                "end": ss.month_end(shown) + timedelta(days=7),
            }
            posts = ss.list_posts(month_filters)
            context.update(
                shown_month=shown,
                shown_month_name=ss.competence_name(shown),
                prev_month=ss.add_months(shown, -1).strftime("%Y-%m"),
                next_month=ss.add_months(shown, 1).strftime("%Y-%m"),
            )

            by_day = {}
            for post in posts:
                by_day.setdefault(post["post_date"], []).append(post)
            context.update(
                weeks=ss.month_grid(shown),
                posts_by_day=by_day,
                calendar_mode=request.args.get("modo") or "mes",
            )
            if context["calendar_mode"] == "semana":
                context.update(_week_context(shown, by_day))
        elif view == "aprovacao":
            context["queue"] = ss.post_approval_queue(service_filters)
        else:
            posts = ss.list_posts(service_filters)
            if view == "kanban":
                context["columns"] = ss.kanban_columns(posts)
            else:
                context["by_date"] = ss.group_by_date(posts)
            context["post_total"] = len(posts)

        # Cliente e mês escolhidos: atalho para o cronograma do mês.
        competence = None
        if view == "calendario":
            competence = context.get("shown_month")
        elif filters.get("month"):
            competence = filters["month"]
        elif filters.get("period") in ("current", "next", "plus2"):
            competence = ss.period_range(filters["period"])[0]
        if filters.get("client_id") and competence and view != "aprovacao":
            found = ss.list_calendars(
                client_id=filters["client_id"], competences=[competence]
            )
            context["month_calendar"] = found[0] if found else None

        return render_template(
            "social/index.html",
            active_page="social",
            tab="conteudos",
            view=view,
            views=VIEWS,
            filters=filters,
            query_args=lambda **o: _query_args(filters, **o),
            periods=ss.PERIODS,
            formats=ss.FORMATS,
            post_statuses=ss.POST_STATUSES,
            users=users,
            clients=clients,
            can_edit=ss.can_edit(current_role()),
            can_configure=can_manage_team(),
            current_user_id=current_user_id(),
            today=ss.now_local().date(),
            message=request.args.get("message"),
            error=request.args.get("error"),
            **context,
        )

    def _week_context(shown, by_day):
        """Semana exibida no modo semana (?semana=AAAA-MM-DD, segunda)."""
        today = ss.now_local().date()
        raw = ss.parse_date(request.args.get("semana"))
        base = raw or (today if ss.month_start(today) == shown else shown)
        monday = base - timedelta(days=base.weekday())
        days = [monday + timedelta(days=i) for i in range(7)]
        return {
            "week_days": days,
            "prev_week": (monday - timedelta(days=7)).isoformat(),
            "next_week": (monday + timedelta(days=7)).isoformat(),
        }

    # ========================================================
    # PEÇA
    # ========================================================

    @app.route("/social/pecas/nova", methods=["GET", "POST"])
    @login_required
    def nova_peca_social():
        if not ss.can_edit(current_role()):
            return redirect(
                url_for("social", error="Você não tem permissão para criar peças.")
            )

        users, clients = _people_and_clients(social_only=True)
        error = None
        client_id = request.values.get("cliente") or ""
        settings = (
            sp.get_client_settings(client_id) if ss._uuid_or_none(client_id) else None
        )
        post = {
            "client_id": client_id,
            "format": "static",
            "origin": "organic",
            "status": "pauta",
            "owner_id": settings["owner_id"] if settings else current_user_id(),
            "approver_id": settings["approver_id"]
            if settings
            else sp.get_default_approver_id(),
            "designer_id": settings["designer_id"] if settings else None,
            "editor_id": settings["editor_id"] if settings else None,
            "hashtags": settings["hashtags"] if settings else None,
            "post_at_input": request.values.get("data", "")
            and f"{request.values['data']}T{sp.DEFAULT_TIME.strftime('%H:%M')}",
        }

        if request.method == "POST":
            data, error = ss.parse_post_form(
                request.form, _valid_user_ids(users), {c["id"] for c in clients}
            )
            if not error:
                post_id = ss.create_post(data, current_user_id())
                return redirect(
                    url_for("peca_social", post_id=post_id, message="Peça criada.")
                )
            post = {**post, **{k: v for k, v in request.form.items()}}
            post["post_at_input"] = request.form.get("post_at")

        return render_template(
            "social/post_form.html",
            active_page="social",
            post=post,
            is_new=True,
            users=users,
            clients=clients,
            error=error,
            pillars=ss.PILLARS,
            origins=ss.ORIGINS,
            collab_clients=_collab_clients(),
            can_edit=True,
            next_url=_next_url(url_for("social")),
        )

    @app.route("/social/pecas/<uuid:post_id>", methods=["GET", "POST"])
    @login_required
    def peca_social(post_id):
        if request.method == "GET":
            _auto_approve()
        post = ss.get_post(post_id)
        if not post:
            return redirect(url_for("social", error="Peça não encontrada."))

        users, clients = _people_and_clients()
        can_edit = ss.can_edit(current_role())
        error = None

        if request.method == "POST":
            if not can_edit:
                error = "Você não tem permissão para editar peças."
            else:
                data, error = ss.parse_post_form(request.form, _valid_user_ids(users))
                if not error:
                    ss.update_post(post, data, current_user_id())
                    return redirect(
                        url_for(
                            "peca_social",
                            post_id=post_id,
                            message="Peça salva.",
                            next=request.form.get("next") or None,
                        )
                    )

        events = ss.list_events(post_id=post["id"])
        siblings = (
            ss.list_posts({"calendar_id": post["calendar_id"]})
            if post["calendar_id"]
            else []
        )
        ids = [p["id"] for p in siblings]
        index = ids.index(post["id"]) if post["id"] in ids else -1

        return render_template(
            "social/post_form.html",
            active_page="social",
            post=post,
            is_new=False,
            users=users,
            clients=clients,
            error=error or request.args.get("error"),
            message=request.args.get("message"),
            pillars=ss.PILLARS,
            origins=ss.ORIGINS,
            collab_clients=_collab_clients(),
            can_edit=can_edit,
            transfer_targets=ss.transfer_targets(post) if can_edit else [],
            can_review=ss.can_decide_review(post, current_user_id(), current_role()),
            next_status=ss.next_status(post),
            arrow_status=ss.arrow_status(post),
            previous_status=ss.previous_status(post),
            events=events,
            messages=ss.list_messages(post_id=post["id"]),
            rounds=post["rounds"],
            days_with_client=ss.days_with_client(events),
            tasks=sp.linked_tasks(post_id=post["id"]),
            next_url=_next_url(
                url_for("cronograma_social", calendar_id=post["calendar_id"])
                if post["calendar_id"]
                else url_for("social")
            ),
            position=index + 1 if index >= 0 else None,
            sibling_total=len(siblings),
            previous_post=siblings[index - 1] if index > 0 else None,
            next_post=siblings[index + 1] if 0 <= index < len(siblings) - 1 else None,
        )

    def _adjust_task_url(post, result, fallback):
        """
        Reprovou ou o cliente pediu ajuste: abre a tarefa de ajuste criada,
        para revisar prazo, prioridade e detalhes; Salvar volta para a peça.
        """
        if not result or not result.get("adjust") or not result.get("tasks"):
            return None
        task_id = sp.latest_adjust_task_id(post["id"])
        if not task_id:
            return None
        return url_for(
            "editar_tarefa",
            task_id=task_id,
            next=fallback,
            message="Tarefa de ajuste criada. Revise o prazo, a prioridade e o que mais "
            "precisar e clique em Salvar.",
        )

    def _move_response(post, result, error, fallback):
        if _wants_json():
            if error:
                return jsonify({"ok": False, "error": error}), 400
            fresh = ss.get_post(post["id"])
            return jsonify(
                {
                    "ok": True,
                    "status": result["status"],
                    "status_label": ss.POST_STATUSES[result["status"]],
                    "warning": result.get("warning"),
                    "tasks": result.get("tasks") or 0,
                    "rounds": fresh["rounds"] if fresh else 0,
                    "task_url": _adjust_task_url(post, result, fallback),
                }
            )

        if error:
            return redirect(_with(fallback, error=error))

        task_url = _adjust_task_url(post, result, fallback)
        if task_url:
            return redirect(task_url)

        message = "Etapa atualizada: " + ss.POST_STATUSES[result["status"]] + "."
        if result.get("tasks"):
            message += f" {result['tasks']} tarefa(s) criada(s) em Tarefas."
        if result.get("warning"):
            message += " " + result["warning"]
        return redirect(_with(fallback, message=message))

    @app.route("/social/pecas/<uuid:post_id>/mover", methods=["POST"])
    @login_required
    def mover_peca_social(post_id):
        post = ss.get_post(post_id)
        fallback = _next_url(url_for("peca_social", post_id=post_id))
        if not post:
            return _move_response(
                {"id": str(post_id)}, None, "Peça não encontrada.", fallback
            )

        target = request.form.get("status")
        if target == "__next__":
            target = ss.arrow_status(post)
        elif target == "__previous__":
            target = ss.previous_status(post)

        result, error = ss.move_post(
            post,
            target,
            current_user_id(),
            current_role(),
            comment=request.form.get("comment"),
            link=request.form.get("link"),
        )
        return _move_response(post, result, error, fallback)

    @app.route("/social/pecas/<uuid:post_id>/campo", methods=["POST"])
    @login_required
    def campo_peca_social(post_id):
        """Edição rápida de uma coluna da Lista por cliente (JSON)."""
        if not ss.can_edit(current_role()):
            return jsonify({"ok": False, "error": "Você não tem permissão para editar peças."}), 403
        post = ss.get_post(post_id)
        if not post:
            return jsonify({"ok": False, "error": "Peça não encontrada."}), 404

        users = list_active_users()
        error = ss.update_post_field(
            post,
            request.form.get("field"),
            request.form.get("value", ""),
            current_user_id(),
            _valid_user_ids(users),
        )
        if error:
            return jsonify({"ok": False, "error": error}), 400

        fresh = ss.get_post(post_id)
        return jsonify(
            {
                "ok": True,
                "code": fresh["code"],
                "title": fresh["title"] or "",
                "format": fresh["format"],
                "post_at": fresh["post_at_input"],
                "owner_id": fresh["owner_id"] or "",
                "moved": fresh["code"] != post["code"],
            }
        )

    # ========================================================
    # CHAT INTERNO
    # ========================================================

    def _chat_back(post_id=None, calendar_id=None, error=None):
        if post_id:
            url = url_for("peca_social", post_id=post_id, next=request.form.get("next") or None)
        else:
            url = url_for("cronograma_social", calendar_id=calendar_id, aba="chat")
        return redirect(_with(url, error=error) + "#chat")

    @app.route("/social/pecas/<uuid:post_id>/chat", methods=["POST"])
    @login_required
    def chat_peca_social(post_id):
        if not ss.get_post(post_id):
            return redirect(url_for("social", error="Peça não encontrada."))
        error = ss.add_message(request.form.get("body"), current_user_id(), post_id=post_id)
        return _chat_back(post_id=post_id, error=error)

    @app.route("/social/cronogramas/<uuid:calendar_id>/chat", methods=["POST"])
    @login_required
    def chat_cronograma_social(calendar_id):
        if not ss.get_calendar(calendar_id):
            return redirect(url_for("cronogramas_social", error="Cronograma não encontrado."))
        error = ss.add_message(
            request.form.get("body"), current_user_id(), calendar_id=calendar_id
        )
        return _chat_back(calendar_id=calendar_id, error=error)

    @app.route("/social/chat/<uuid:message_id>/excluir", methods=["POST"])
    @login_required
    def excluir_mensagem_social(message_id):
        row, error = ss.delete_message(message_id, current_user_id(), current_role())
        if not row:
            return redirect(url_for("social", error=error))
        return _chat_back(
            post_id=row["post_id"], calendar_id=row["calendar_id"], error=error
        )

    @app.route("/social/pecas/<uuid:post_id>/reprovar", methods=["POST"])
    @login_required
    def reprovar_peca_social(post_id):
        post = ss.get_post(post_id)
        fallback = _next_url(url_for("peca_social", post_id=post_id))
        if not post:
            return redirect(url_for("social", error="Peça não encontrada."))

        result, error = ss.reject_review(
            post, current_user_id(), current_role(), request.form.get("comment")
        )
        return _move_response(post, result, error, fallback)

    @app.route("/social/pecas/<uuid:post_id>/remarcar", methods=["POST"])
    @login_required
    def remarcar_peca_social(post_id):
        post = ss.get_post(post_id)
        day = ss.parse_date(request.form.get("date"))

        if not post or not day:
            return jsonify({"ok": False, "error": "Data inválida."}), 400
        if not ss.can_edit(current_role()):
            return jsonify(
                {"ok": False, "error": "Você não tem permissão para remarcar."}
            ), 403

        post_at = ss.reschedule_post(post, day, current_user_id())
        fresh = ss.get_post(post_id)
        return jsonify(
            {
                "ok": True,
                "post_at": post_at.isoformat(),
                "code": fresh["code"] if fresh else post["code"],
            }
        )

    @app.route("/social/pecas/<uuid:post_id>/transferir", methods=["POST"])
    @login_required
    def transferir_peca_social(post_id):
        post = ss.get_post(post_id)
        if not post:
            return redirect(url_for("social", error="Peça não encontrada."))
        back = request.form.get("next") or None
        if not ss.can_edit(current_role()):
            error = "Você não tem permissão para transferir peças."
        else:
            _, error = ss.transfer_post(
                post,
                request.form.get("calendar_id"),
                ss.parse_date(request.form.get("date")),
                current_user_id(),
            )
        if error:
            return redirect(
                url_for("peca_social", post_id=post_id, error=error, next=back)
            )
        fresh = ss.get_post(post_id)
        return redirect(
            url_for(
                "peca_social",
                post_id=post_id,
                message=f"Peça transferida: agora é {fresh['code']}.",
                next=(
                    url_for("cronograma_social", calendar_id=fresh["calendar_id"])
                    if fresh.get("calendar_id")
                    else back
                ),
            )
        )

    @app.route("/social/pecas/<uuid:post_id>/excluir", methods=["POST"])
    @login_required
    def excluir_peca_social(post_id):
        if not ss.can_edit(current_role()):
            return redirect(
                url_for("social", error="Você não tem permissão para excluir peças.")
            )

        ss.delete_post(post_id)
        return redirect(_with(_next_url(url_for("social")), message="Peça excluída."))

    # ========================================================
    # CRONOGRAMA
    # ========================================================

    @app.route("/social/cronogramas/<uuid:calendar_id>", methods=["GET", "POST"])
    @login_required
    def cronograma_social(calendar_id):
        if request.method == "GET":
            _auto_approve()
        calendar = ss.get_calendar(calendar_id)
        if not calendar:
            return redirect(
                url_for("cronogramas_social", error="Cronograma não encontrado.")
            )

        users = list_active_users()
        error = None
        if request.method == "POST":
            data, error = ss.parse_calendar_form(request.form, _valid_user_ids(users))
            if not error:
                error = ss.update_calendar(
                    calendar, data, current_user_id(), current_role()
                )
            if not error:
                return redirect(
                    url_for(
                        "cronograma_social",
                        calendar_id=calendar_id,
                        message="Cronograma salvo.",
                        aba="detalhes",
                    )
                )

        # As peças do cronograma e as collabs do cliente no mesmo mês: a
        # peça é uma só e aparece no cronograma de cada cliente dela.
        posts = ss.list_posts({"calendar_id": calendar["id"], "with_collabs": True})
        collab_sources = {}
        for p in posts:
            if p["calendar_id"] and p["calendar_id"] != calendar["id"]:
                collab_sources.setdefault(p["calendar_id"], p["client_name"])
        feed = sorted(posts, key=lambda p: p["post_at"], reverse=True)
        previous, following = ss.calendar_neighbors(calendar)
        approver_id = sp.get_default_approver_id()

        return render_template(
            "social/calendar.html",
            can_delete=can_manage_team(),
            active_page="social",
            calendar=calendar,
            posts=posts,
            feed=feed,
            feed_data=[
                {
                    "code": p["code"],
                    "title": p["title"] or "",
                    "date": p["post_at"].strftime("%d/%m %H:%M"),
                    "status_label": p["status_label"],
                    "status_color": p["status_color"],
                    "format": p["format"],
                    "format_label": p["format_label"],
                    "caption": p["caption"] or "",
                    "preview": p["preview"],
                    "url": url_for("peca_social", post_id=p["id"], next=request.path),
                }
                for p in feed
            ],
            progress=ss.progress_from_posts(posts),
            collab_sources=collab_sources,
            collab_only=bool(posts) and all(p["calendar_id"] != calendar["id"] for p in posts),
            events=ss.list_events(calendar_id=calendar["id"]),
            messages=ss.list_messages(calendar_id=calendar["id"]),
            tasks=sp.linked_tasks(calendar_id=calendar["id"]),
            users=users,
            previous_calendar=previous,
            next_calendar=following,
            can_edit=ss.can_edit(current_role()),
            can_review=ss.can_decide_calendar_review(
                current_user_id(), current_role(), approver_id
            ),
            side_tab=request.args.get("aba") or "historico",
            error=error or request.args.get("error"),
            message=request.args.get("message"),
            here=request.path,
        )

    @app.route("/social/cronogramas/<uuid:calendar_id>/mover", methods=["POST"])
    @login_required
    def mover_cronograma_social(calendar_id):
        calendar = ss.get_calendar(calendar_id)
        fallback = _next_url(url_for("cronograma_social", calendar_id=calendar_id))
        if not calendar:
            error, result = "Cronograma não encontrado.", None
        else:
            target = request.form.get("status")
            if target == "__next__":
                target = calendar["next_status"]
            result, error = ss.move_calendar(
                calendar,
                target,
                current_user_id(),
                current_role(),
                comment=request.form.get("comment"),
            )

        if _wants_json():
            if error:
                return jsonify({"ok": False, "error": error}), 400
            return jsonify(
                {
                    "ok": True,
                    "status": result["status"],
                    "status_label": ss.CALENDAR_STATUSES[result["status"]],
                }
            )
        if error:
            return redirect(_with(fallback, error=error))
        return redirect(
            _with(
                fallback,
                message="Etapa do cronograma: "
                + ss.CALENDAR_STATUSES[result["status"]]
                + ".",
            )
        )

    @app.route("/social/cronogramas/<uuid:calendar_id>/dia", methods=["POST"])
    @login_required
    def dia_cronograma_social(calendar_id):
        calendar = ss.get_calendar(calendar_id)
        day = ss.parse_date(request.form.get("date"))
        if not calendar or not day:
            return jsonify({"ok": False, "error": "Data inválida."}), 400

        error = ss.set_develop_on(calendar, day, current_user_id(), current_role())
        if error:
            return jsonify({"ok": False, "error": error}), 403
        return jsonify({"ok": True, "date": day.isoformat()})

    @app.route("/social/cronogramas/<uuid:calendar_id>/tarefas", methods=["POST"])
    @login_required
    def tarefas_cronograma_social(calendar_id):
        calendar = ss.get_calendar(calendar_id)
        back = url_for("cronograma_social", calendar_id=calendar_id)
        if not calendar or not ss.can_edit(current_role()):
            return redirect(_with(back, error="Não foi possível criar as tarefas."))

        created, note = sp.create_missing_calendar_task(calendar, current_user_id())
        if note:
            return redirect(_with(back, error=note, aba="tarefas"))
        return redirect(
            _with(
                back,
                aba="tarefas",
                message=(
                    "Tarefa do cronograma criada em Tarefas."
                    if created
                    else "A tarefa do cronograma já existia."
                ),
            )
        )

    @app.route("/social/cronogramas/<uuid:calendar_id>/excluir", methods=["POST"])
    @login_required
    def excluir_cronograma_social(calendar_id):
        calendar = ss.get_calendar(calendar_id)
        if not calendar or not can_manage_team():
            return redirect(
                url_for(
                    "cronogramas_social",
                    error="Só admin, coordenador ou supervisor excluem cronogramas.",
                )
            )

        error = ss.delete_calendar(calendar_id, current_user_id())
        if error:
            return redirect(
                url_for("cronograma_social", calendar_id=calendar_id, error=error)
            )
        return redirect(
            url_for(
                "cronogramas_social",
                message=(
                    f"Cronograma {calendar['client_name']} · "
                    f"{calendar['competence_label']} excluído com os criativos. "
                    "As tarefas abertas dele foram canceladas."
                ),
            )
        )

    # ========================================================
    # CLIENTE
    # ========================================================

    @app.route("/clientes/<uuid:client_id>/social")
    @login_required
    def cliente_social(client_id):
        client = get_client(client_id)
        if not client:
            return redirect(url_for("clientes", message="Cliente não encontrado."))

        _auto_approve()
        panel = ss.client_panel(str(client_id))
        calendars = ss.list_calendars(client_id=str(client_id))

        return render_template(
            "social/client.html",
            active_page="clientes",
            client=client,
            client_tab="social",
            panel=panel,
            calendars=calendars,
            approval_days=ss.get_client_approval_days(client_id),
            default_approval_days=ss.get_default_approval_days(),
            develop_day=sp.get_client_settings(str(client_id))["develop_day"],
            can_configure=can_manage_team(),
            can_edit=ss.can_edit(current_role()),
            message=request.args.get("message"),
            error=request.args.get("error"),
        )

    @app.route("/clientes/<uuid:client_id>/social/aprovacao", methods=["POST"])
    @login_required
    def aprovacao_cliente_social(client_id):
        back = url_for("cliente_social", client_id=client_id)
        if not can_manage_team():
            return redirect(
                _with(
                    back,
                    error="Só admin, coordenador ou supervisor mudam o prazo.",
                )
            )
        error = ss.save_client_approval_days(
            client_id, request.form.get("approval_days"), current_user_id()
        )
        if error:
            return redirect(_with(back, error=error))
        return redirect(_with(back, message="Prazo de aprovação automática salvo."))

    @app.route("/clientes/<uuid:client_id>/social/gerar", methods=["GET", "POST"])
    @login_required
    def gerar_mes_social(client_id):
        client = get_client(client_id)
        if not client:
            return redirect(url_for("clientes", message="Cliente não encontrado."))
        if not ss.can_edit(current_role()):
            return redirect(
                url_for(
                    "cliente_social",
                    client_id=client_id,
                    error="Você não tem permissão para gerar cronogramas.",
                )
            )

        users = list_active_users()
        settings = sp.get_client_settings(str(client_id))
        error = None
        form = None

        if request.method == "POST":
            params, error = sp.parse_generate_form(request.form, _valid_user_ids(users))
            if not error:
                calendar_id, summary, error = sp.generate_month(
                    str(client_id), params, current_user_id()
                )
            if not error:
                message = f"Cronograma criado com {summary['posts']} peça(s)"
                message += (
                    " e a tarefa do cronograma em Tarefas."
                    if summary["tasks"]
                    else "."
                )
                if summary.get("task_note"):
                    message += " " + summary["task_note"]
                return redirect(
                    url_for(
                        "cronograma_social", calendar_id=calendar_id, message=message
                    )
                )
            form = request.form

        competence = (
            ss.parse_competence(request.args.get("mes")) or sp.default_competence()
        )
        existing = {
            c["competence"] for c in ss.list_calendars(client_id=str(client_id))
        }

        return render_template(
            "social/generate.html",
            active_page="clientes",
            client=client,
            client_tab="social",
            settings=settings,
            users=users,
            competences=sp.first_competence_choices(),
            competence=competence.strftime("%Y-%m"),
            existing=[m.strftime("%Y-%m") for m in existing],
            weekday_names=ss.WEEKDAY_NAMES,
            develop_on=sp.manual_develop_on(
                competence, settings.get("develop_day")
            ).isoformat(),
            form=form,
            error=error,
        )

    # ========================================================
    # CONFIGURAÇÕES
    # ========================================================

    @app.route("/social/configuracoes", methods=["GET", "POST"])
    @login_required
    def configuracoes_social():
        if not can_manage_team():
            return redirect(
                url_for(
                    "social",
                    error="Só admin, coordenador ou supervisor mudam as configurações.",
                )
            )

        users = list_active_users()
        message = None
        error = None

        routine_clients = sp.list_routine_clients()

        if request.method == "POST" and request.form.get("form") == "routine":
            days, hours, owners = {}, {}, {}
            valid_ids = _valid_user_ids(users)
            for client in routine_clients:
                day, error = sp.parse_develop_day(
                    request.form.get(f"day_{client['id']}")
                )
                if not error:
                    hours[client["id"]], error = sp.parse_calendar_hours(
                        request.form.get(f"hours_{client['id']}")
                    )
                if error:
                    error = f"{client['name']}: {error}"
                    break
                days[client["id"]] = day
                owner = request.form.get(f"owner_{client['id']}") or None
                owners[client["id"]] = owner if owner in valid_ids else None
            if not error:
                sp.save_develop_days(days, current_user_id(), hours, owners)
                created = sp.run_calendar_routine(force=True)
                message = "Dias do cronograma salvos."
                if created:
                    message += f" {created} cronograma(s) criado(s) com a tarefa."
                routine_clients = sp.list_routine_clients()
        elif request.method == "POST":
            approver = request.form.get("approver_id") or None
            if approver and approver not in _valid_user_ids(users):
                approver = None
            sp.save_default_approver_id(approver, current_user_id())
            error = ss.save_default_approval_days(
                request.form.get("approval_days"), current_user_id()
            )
            message = None if error else "Configurações salvas."

        return render_template(
            "social/settings.html",
            active_page="social",
            users=users,
            approver_id=sp.get_default_approver_id(),
            approval_days=ss.get_default_approval_days(),
            max_approval_days=ss.MAX_APPROVAL_DAYS,
            routine_clients=routine_clients,
            lead_days=sp.ROUTINE_LEAD_BUSINESS_DAYS,
            max_develop_day=sp.MAX_DEVELOP_BUSINESS_DAY,
            default_hours=sp.CALENDAR_TASK_HOURS,
            message=message,
            error=error,
        )


def _with(url, **params):
    """Acrescenta message/error na URL de volta."""
    from urllib.parse import urlencode

    query = urlencode({k: v for k, v in params.items() if v})
    if not query:
        return url
    return url + ("&" if "?" in url else "?") + query
