"""
Módulo de Social Media (services/social_service.py e social_planning.py).

  /social                                   Kanban, Calendário, Lista por
                                            cliente, Fila de aprovação e
                                            Grade do mês (?visao=)
  /social/pecas/nova                        nova peça avulsa
  /social/pecas/<id>                        ver/editar a peça
  /social/pecas/<id>/mover                  mudar a etapa (Kanban, botões)
  /social/pecas/<id>/reprovar               reprovação interna
  /social/pecas/<id>/remarcar               arrastar no calendário
  /social/pecas/<id>/excluir
  /social/cronogramas/<id>                  ver/editar o cronograma
  /social/cronogramas/<id>/tarefas          criar as tarefas do playbook
  /social/cronogramas/<id>/excluir
  /social/configuracoes                     aprovador padrão
  /clientes/<id>/social                     aba Social media do cliente
  /clientes/<id>/social/gerar               "Gerar mês" (Novo cronograma)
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
    "kanban": ("Kanban", "bi-kanban"),
    "calendario": ("Calendário", "bi-calendar3"),
    "lista": ("Lista por cliente", "bi-list-ul"),
    "aprovacao": ("Fila de aprovação", "bi-hourglass-split"),
    "grade": ("Grade do mês", "bi-grid-3x3"),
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


def _people_and_clients():
    users = list_active_users()
    clients = [c for c in list_clients() if c.get("is_active") is not False]
    return users, clients


def _valid_user_ids(users):
    return {user["id"] for user in users}


def register_social_routes(app, login_required):
    @app.context_processor
    def inject_social_helpers():
        return {
            "social_statuses": ss.POST_STATUSES,
            "social_formats": ss.FORMATS,
            "social_format_icons": ss.FORMAT_ICONS,
        }

    # ========================================================
    # VISÕES
    # ========================================================

    @app.route("/social")
    @login_required
    def social():
        view = request.args.get("visao") or "kanban"
        if view not in VIEWS:
            view = "kanban"

        filters = _filters_from_request()
        users, clients = _people_and_clients()
        service_filters = _service_filters(filters)
        context = {}

        if view in ("calendario", "grade"):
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

            if view == "calendario":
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
            else:
                social_clients = ss.social_clients()
                if filters["client_id"]:
                    social_clients = [
                        c for c in social_clients if c["id"] == filters["client_id"]
                    ]
                month_posts = [p for p in posts if p["competence"] == shown]
                calendars = ss.list_calendars(competences=[shown])
                grade_weeks, grade_rows = ss.grade(
                    shown, month_posts, calendars, social_clients
                )
                context.update(grade_weeks=grade_weeks, grade_rows=grade_rows)
        elif view == "aprovacao":
            context["queue"] = ss.approval_queue(service_filters)
        else:
            posts = ss.list_posts(service_filters)
            if view == "kanban":
                context["columns"] = ss.kanban_columns(posts)
            else:
                context["groups"] = ss.group_by_client_week(posts)
            context["post_total"] = len(posts)

        return render_template(
            "social/index.html",
            active_page="social",
            view=view,
            views=VIEWS,
            filters=filters,
            query_args=lambda **o: _query_args(filters, **o),
            periods=ss.PERIODS,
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

        users, clients = _people_and_clients()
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
            and f"{request.values['data']}T18:00",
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
            can_edit=True,
            next_url=_next_url(url_for("social")),
        )

    @app.route("/social/pecas/<uuid:post_id>", methods=["GET", "POST"])
    @login_required
    def peca_social(post_id):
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

        return render_template(
            "social/post_form.html",
            active_page="social",
            post=post,
            is_new=False,
            users=users,
            clients=clients,
            error=error,
            message=request.args.get("message"),
            pillars=ss.PILLARS,
            origins=ss.ORIGINS,
            can_edit=can_edit,
            can_review=ss.can_decide_review(post, current_user_id(), current_role()),
            next_status=ss.next_status(post),
            previous_status=ss.previous_status(post),
            events=events,
            rounds=post["rounds"],
            days_with_client=ss.days_with_client(events),
            tasks=sp.linked_tasks(post_id=post["id"]),
            next_url=_next_url(url_for("social")),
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
                }
            )

        if error:
            return redirect(_with(fallback, error=error))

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
            target = ss.next_status(post)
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
        calendar = ss.get_calendar(calendar_id)
        if not calendar:
            return redirect(url_for("social", error="Cronograma não encontrado."))

        error = None
        if request.method == "POST":
            error = ss.update_calendar(
                calendar, request.form, current_user_id(), current_role()
            )
            if not error:
                return redirect(
                    _with(
                        _next_url(
                            url_for("cronograma_social", calendar_id=calendar_id)
                        ),
                        message="Cronograma salvo.",
                    )
                )

        posts = ss.list_posts({"calendar_id": calendar["id"]})

        return render_template(
            "social/calendar.html",
            active_page="social",
            calendar=calendar,
            posts=posts,
            events=ss.list_events(calendar_id=calendar["id"]),
            tasks=sp.linked_tasks(calendar_id=calendar["id"]),
            calendar_statuses=ss.CALENDAR_STATUSES,
            can_edit=ss.can_edit(current_role()),
            error=error or request.args.get("error"),
            message=request.args.get("message"),
            next_url=_next_url(""),
        )

    @app.route("/social/cronogramas/<uuid:calendar_id>/tarefas", methods=["POST"])
    @login_required
    def tarefas_cronograma_social(calendar_id):
        calendar = ss.get_calendar(calendar_id)
        back = url_for("cronograma_social", calendar_id=calendar_id)
        if not calendar or not ss.can_edit(current_role()):
            return redirect(_with(back, error="Não foi possível criar as tarefas."))

        created, note = sp.create_missing_playbook_tasks(
            calendar, None, current_user_id()
        )
        if note:
            return redirect(_with(back, error=note))
        return redirect(
            _with(
                back,
                message=(
                    f"{created} tarefa(s) criada(s) em Tarefas."
                    if created
                    else "As tarefas do mês já existiam."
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
                    "social",
                    error="Só admin, coordenador ou supervisor excluem cronogramas.",
                )
            )

        ss.delete_calendar(calendar_id)
        return redirect(
            url_for(
                "cliente_social",
                client_id=calendar["client_id"],
                message=(
                    "Cronograma excluído. As tarefas criadas por ele "
                    "continuam em Tarefas."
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

        panel = ss.client_panel(str(client_id))
        calendars = ss.list_calendars(client_id=str(client_id))

        return render_template(
            "social/client.html",
            active_page="clientes",
            client=client,
            client_tab="social",
            panel=panel,
            calendars=calendars,
            can_edit=ss.can_edit(current_role()),
            message=request.args.get("message"),
            error=request.args.get("error"),
        )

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
                    f" e {summary['tasks']} tarefa(s) em Tarefas."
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

        if request.method == "POST":
            approver = request.form.get("approver_id") or None
            if approver and approver not in _valid_user_ids(users):
                approver = None
            sp.save_default_approver_id(approver, current_user_id())
            message = "Configurações salvas."

        return render_template(
            "social/settings.html",
            active_page="social",
            users=users,
            approver_id=sp.get_default_approver_id(),
            message=message,
        )


def _with(url, **params):
    """Acrescenta message/error na URL de volta."""
    from urllib.parse import urlencode

    query = urlencode({k: v for k, v in params.items() if v})
    if not query:
        return url
    return url + ("&" if "?" in url else "?") + query
