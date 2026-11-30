"""
Rotas do relatório do cliente.

A tela lê o relatório salvo no banco. Quando ele ainda não existe ou
está velho, a própria tela chama /api/relatorios/.../atualizar em
segundo plano e recarrega ao terminar (mesmo modelo do Overview).

As regras ficam em services/report_metrics.py (puras) e
services/client_report_service.py (Meta e banco).
"""

import json
from datetime import datetime

from flask import jsonify, redirect, render_template, request, url_for

from routes.permissions import current_user_id
from services.client_report_service import (
    ReportUnavailable,
    default_period,
    delete_layout,
    generate_snapshot,
    get_layout,
    get_snapshot,
    meta_status,
    parse_period,
    save_layout,
    save_overrides,
    today,
)
from services.client_service import get_client
from services.optimization_log_service import (
    build_chart_markers,
    chart_categories,
    list_logs,
)
from services.report_metrics import (
    KPI_PRESET,
    PRESETS,
    LayoutError,
    build_blocks,
    clean_layout,
    clean_overrides,
    editor_catalog,
    is_stale,
    preset_layout,
)
from services.task_service import APP_TZ


def _period_from(source):
    """Período do pedido (query string ou JSON); padrão: últimos 30 dias."""
    period = parse_period(source.get("since"), source.get("until"))

    return period or default_period()


def _period_label(since, until):
    return f"{since.strftime('%d/%m/%Y')} - {until.strftime('%d/%m/%Y')}"


def _from_fetch():
    """Cabeçalho que um formulário de outro site não consegue enviar."""
    return request.headers.get("X-Requested-With") == "fetch"


def _chart_markers(client_id, since, until):
    try:
        return build_chart_markers(
            list_logs(client_id, since=since, until=until, only_confirmed=True)
        )
    except Exception as exc:
        print(f"ERRO AO CARREGAR LOG DE OTIMIZAÇÕES: {exc}")
        return []


def register_report_routes(app, login_required):

    @app.route("/relatorios/cliente/<uuid:client_id>")
    @login_required
    def relatorio_cliente(client_id):
        client = get_client(client_id)

        if not client:
            return redirect(url_for("relatorios"))

        since, until = _period_from(request.args)

        blocks, is_custom = get_layout(client)
        status, _, _ = meta_status(client_id)
        snapshot = get_snapshot(client_id, since, until)

        views = []
        stale = False
        markers = []

        if snapshot:
            views = build_blocks(
                blocks, snapshot["data"], snapshot["overrides"], today()
            )
            stale = is_stale(
                snapshot["data"],
                snapshot["generated_at"],
                until,
                datetime.now(APP_TZ),
            )

            if any(view.get("show_log") for view in views):
                markers = _chart_markers(client["id"], since, until)

        age_minutes = (
            int((datetime.now(APP_TZ) - snapshot["generated_at"])
                .total_seconds() // 60)
            if snapshot else None
        )

        overrides = snapshot["overrides"] if snapshot else {}

        return render_template(
            "relatorio_cliente.html",
            active_page="relatorios",
            client_tab="relatorio",
            client=client,
            since=since.isoformat(),
            until=until.isoformat(),
            period_label=_period_label(since, until),
            meta_status=status,
            snapshot=snapshot,
            generated_at=snapshot["generated_at"] if snapshot else None,
            age_minutes=age_minutes,
            account_errors=(
                len(snapshot["data"].get("account_errors") or [])
                if snapshot else 0
            ),
            stale=stale,
            blocks=views,
            is_custom_layout=is_custom,
            edited_count=(
                len(overrides.get("metrics") or {})
                + len(overrides.get("texts") or {})
            ),
            optimization_markers=markers,
            log_categories=chart_categories(),
            message=request.args.get("message"),
        )

    @app.route(
        "/api/relatorios/cliente/<uuid:client_id>/atualizar",
        methods=["POST"],
    )
    @login_required
    def atualizar_relatorio_cliente(client_id):
        """
        Busca o relatório na Meta e salva. Chamado pela tela: sozinho
        quando o relatório não existe ou está velho, ou pelo botão
        "Atualizar agora" (force).
        """
        if not _from_fetch():
            return jsonify({"success": False, "error": "Forbidden"}), 403

        if not get_client(client_id):
            return jsonify({
                "success": False, "error": "Cliente não encontrado."
            }), 404

        payload = request.get_json(silent=True) or {}
        since, until = _period_from(payload)

        try:
            generated = generate_snapshot(
                client_id, since, until, force=bool(payload.get("force"))
            )
        except ReportUnavailable as exc:
            return jsonify({
                "success": False, "status": exc.status, "error": str(exc),
            }), 409
        except Exception as exc:
            print(f"ERRO AO GERAR RELATÓRIO {client_id}: {exc}")
            return jsonify({
                "success": False,
                "status": "error",
                "error": "Não foi possível buscar os dados da Meta agora.",
            }), 500

        return jsonify({"success": True, "generated": generated})

    @app.route(
        "/relatorios/cliente/<uuid:client_id>/ajustes", methods=["POST"]
    )
    @login_required
    def salvar_ajustes_relatorio(client_id):
        """Valores e textos alterados à mão antes de exportar."""
        if not _from_fetch():
            return jsonify({"success": False, "error": "Forbidden"}), 403

        client = get_client(client_id)

        if not client:
            return jsonify({
                "success": False, "error": "Cliente não encontrado."
            }), 404

        payload = request.get_json(silent=True) or {}
        since, until = _period_from(payload)
        blocks, _ = get_layout(client)

        try:
            overrides = clean_overrides(
                payload.get("overrides"),
                {block["id"] for block in blocks if block["type"] == "text"},
            )
        except LayoutError as exc:
            return jsonify({"success": False, "error": str(exc)}), 400

        if not save_overrides(
            client_id, since, until, overrides, current_user_id()
        ):
            return jsonify({
                "success": False,
                "error": "Gere o relatório antes de ajustar os valores.",
            }), 409

        return jsonify({"success": True})

    @app.route(
        "/relatorios/cliente/<uuid:client_id>/modelo",
        methods=["GET", "POST"],
    )
    @login_required
    def modelo_relatorio_cliente(client_id):
        """Editor dos blocos do relatório deste cliente."""
        client = get_client(client_id)

        if not client:
            return redirect(url_for("relatorios"))

        since, until = _period_from(request.values)
        back = url_for(
            "relatorio_cliente",
            client_id=client_id,
            since=since.isoformat(),
            until=until.isoformat(),
        )

        blocks, is_custom = get_layout(client)
        error = None
        notice = None

        if request.method == "POST":
            action = request.form.get("action", "save")

            if action == "preset":
                preset = request.form.get("preset")

                if preset in PRESETS:
                    # Só carrega no editor; vale depois de salvar.
                    blocks = preset_layout(preset)
                    notice = (
                        f"Modelo \"{PRESETS[preset]}\" carregado. "
                        "Revise e clique em Salvar modelo para aplicar."
                    )

            elif action == "reset":
                delete_layout(client_id)

                return redirect(url_for(
                    "relatorio_cliente",
                    client_id=client_id,
                    since=since.isoformat(),
                    until=until.isoformat(),
                    message="O relatório voltou para o modelo padrão.",
                ))

            else:
                try:
                    blocks = clean_layout(
                        json.loads(request.form.get("blocks_json") or "[]")
                    )
                except LayoutError as exc:
                    error = str(exc)
                except ValueError:
                    error = "Não foi possível ler o modelo. Tente de novo."
                else:
                    save_layout(client_id, blocks, current_user_id())

                    return redirect(url_for(
                        "relatorio_cliente",
                        client_id=client_id,
                        since=since.isoformat(),
                        until=until.isoformat(),
                        message="Modelo do relatório salvo.",
                    ))

        return render_template(
            "relatorio_modelo.html",
            active_page="relatorios",
            client_tab="relatorio",
            client=client,
            blocks=blocks,
            is_custom_layout=is_custom,
            presets=PRESETS,
            default_preset=KPI_PRESET.get(
                client.get("kpi_type"), "conversations"
            ),
            catalog=editor_catalog(),
            since=since.isoformat(),
            until=until.isoformat(),
            back_url=back,
            error=error,
            notice=notice,
        )
