"""
Rotas de Configurações.

  /configuracoes            capacidade da equipe, aprovação, produtos e
                            regras do painel (admin e coordenador)
  /configuracoes/usuarios   usuários e permissões (somente admin)
"""

from flask import redirect, render_template, request, url_for

from routes.permissions import can_manage_team, current_user_id, is_admin
from services.password_reset_service import (
    TOKEN_VALID_HOURS,
    create_reset_token,
)
from services.product_service import (
    MAX_PRODUCT_NAME_LENGTH,
    clean_product_name,
    create_product,
    list_products,
    update_product,
)
from services.settings_service import (
    DEFAULT_SETTINGS,
    get_settings,
    list_setting_fields,
    parse_settings,
    save_settings,
)
from services.user_service import (
    DEFAULT_WEEKLY_CAPACITY,
    MIN_PASSWORD_LENGTH,
    USER_ROLES,
    create_user_account,
    get_active_user,
    get_user,
    list_active_users,
    list_users,
    parse_weekly_capacity,
    update_user_access,
    update_user_capacity,
    update_user_supervisor,
    validate_new_user,
)


def register_settings_routes(app, login_required):

    # ========================================================
    # EQUIPE E REGRAS
    # ========================================================

    @app.route("/configuracoes")
    @login_required
    def configuracoes():
        if not can_manage_team():
            return redirect(url_for("home"))

        try:
            users = list_active_users()
            settings = get_settings()
            products = list_products(include_inactive=True)
            error = None
        except Exception as exc:
            print(f"ERRO AO CARREGAR CONFIGURAÇÕES: {exc}")
            users = []
            settings = dict(DEFAULT_SETTINGS)
            products = []
            error = "Não foi possível carregar as configurações. Tente novamente."

        return render_template(
            "configuracoes.html",
            active_page="configuracoes",
            active_tab="equipe",
            users=users,
            setting_groups=list_setting_fields(settings),
            products=products,
            max_product_name_length=MAX_PRODUCT_NAME_LENGTH,
            product_roles={
                key: label for key, label in USER_ROLES.items()
                if key not in ("admin", "coordenador", "manager")
            },
            is_admin=is_admin(),
            error=error,
            message=request.args.get("message"),
        )

    @app.route("/configuracoes/regras", methods=["POST"])
    @login_required
    def atualizar_regras_config():
        if not can_manage_team():
            return redirect(url_for("home"))

        if request.form.get("action") == "reset":
            values = dict(DEFAULT_SETTINGS)
        else:
            values, error = parse_settings(request.form)

            if error:
                return redirect(url_for("configuracoes", message=error))

        save_settings(values, current_user_id())

        return redirect(
            url_for("configuracoes", message="Regras do painel atualizadas.")
        )

    # ========================================================
    # PRODUTOS DOS CLIENTES
    # ========================================================

    def _products_redirect(message):
        return redirect(
            url_for("configuracoes", message=message, _anchor="produtos")
        )

    @app.route("/configuracoes/produtos", methods=["POST"])
    @login_required
    def criar_produto_config():
        if not can_manage_team():
            return redirect(url_for("home"))

        name = clean_product_name(request.form.get("name"))

        if not name:
            return _products_redirect(
                f"Informe o nome do produto (até {MAX_PRODUCT_NAME_LENGTH} "
                "caracteres)."
            )

        error = create_product(
            name, request.form.get("uses_client_manager") == "1"
        )

        return _products_redirect(error or f"Produto {name} cadastrado.")

    @app.route("/configuracoes/produtos/<uuid:product_id>", methods=["POST"])
    @login_required
    def atualizar_produto_config(product_id):
        if not can_manage_team():
            return redirect(url_for("home"))

        name = clean_product_name(request.form.get("name"))

        if not name:
            return _products_redirect(
                f"Informe o nome do produto (até {MAX_PRODUCT_NAME_LENGTH} "
                "caracteres)."
            )

        default_role = request.form.get("default_role", "").strip() or None

        if default_role and default_role not in USER_ROLES:
            return _products_redirect("Tipo de usuário inválido.")

        error = update_product(
            product_id,
            name,
            request.form.get("uses_client_manager") == "1",
            request.form.get("is_active") == "1",
            default_role,
        )

        return _products_redirect(error or f"Produto {name} atualizado.")

    @app.route("/configuracoes/usuarios/<uuid:user_id>", methods=["POST"])
    @login_required
    def atualizar_usuario_config(user_id):
        if not can_manage_team():
            return redirect(url_for("home"))

        user = get_active_user(user_id)

        if not user:
            return redirect(
                url_for("configuracoes", message="Usuário não encontrado.")
            )

        capacity = parse_weekly_capacity(
            request.form.get("weekly_capacity_hours")
        )

        if capacity is None:
            return redirect(
                url_for(
                    "configuracoes",
                    message="Informe uma capacidade semanal entre 0 e 168 horas."
                )
            )

        update_user_capacity(user["id"], capacity)

        return redirect(
            url_for(
                "configuracoes",
                message=f"Capacidade de {user['name']} atualizada."
            )
        )

    # ========================================================
    # USUÁRIOS E PERMISSÕES (somente admin)
    # ========================================================

    def _users_redirect(message):
        return redirect(url_for("configuracoes_usuarios", message=message))

    def _render_users(reset_link=None, reset_user=None):
        """
        Tela de usuários. reset_link é o link de nova senha recém-gerado:
        aparece só nesta resposta, porque não fica guardado em lugar nenhum.
        """
        try:
            users = list_users()
            error = None
        except Exception as exc:
            print(f"ERRO AO CARREGAR USUÁRIOS: {exc}")
            users = []
            error = "Não foi possível carregar os usuários. Tente novamente."

        return render_template(
            "configuracoes_usuarios.html",
            active_page="configuracoes",
            active_tab="usuarios",
            users=users,
            user_roles=USER_ROLES,
            is_admin=True,
            current_user_id=current_user_id(),
            default_capacity=DEFAULT_WEEKLY_CAPACITY,
            min_password_length=MIN_PASSWORD_LENGTH,
            reset_link=reset_link,
            reset_user=reset_user,
            reset_valid_hours=TOKEN_VALID_HOURS,
            error=error,
            message=request.args.get("message"),
        )

    @app.route("/configuracoes/usuarios")
    @login_required
    def configuracoes_usuarios():
        if not is_admin():
            return redirect(
                url_for("configuracoes" if can_manage_team() else "home")
            )

        return _render_users()

    @app.route(
        "/configuracoes/usuarios/<uuid:user_id>/nova-senha",
        methods=["POST"]
    )
    @login_required
    def gerar_link_senha(user_id):
        if not is_admin():
            return redirect(url_for("home"))

        user = get_user(user_id)

        if not user or not user["is_active"]:
            return _users_redirect(
                "Só é possível gerar o link para um usuário ativo."
            )

        token = create_reset_token(user["id"], current_user_id())

        # O link vai direto na página (resposta de um POST), e não em um
        # redirecionamento: assim o token não fica em histórico nem em log.
        return _render_users(
            reset_link=url_for(
                "redefinir_senha", token=token, _external=True
            ),
            reset_user=user,
        )

    @app.route("/configuracoes/usuarios/novo", methods=["POST"])
    @login_required
    def criar_usuario_config():
        if not is_admin():
            return redirect(url_for("home"))

        data = {
            "name": request.form.get("name", "").strip(),
            "email": request.form.get("email", "").strip().lower(),
            "role": request.form.get("role", "").strip(),
            "password": request.form.get("password", ""),
            "weekly_capacity_hours": parse_weekly_capacity(
                request.form.get("weekly_capacity_hours")
            ),
        }

        error = validate_new_user(data)

        if error:
            return _users_redirect(error)

        if not create_user_account(data):
            return _users_redirect("Este e-mail já está cadastrado.")

        return _users_redirect(
            f"Usuário {data['name']} criado. "
            "Envie o e-mail e a senha provisória para a pessoa."
        )

    @app.route(
        "/configuracoes/usuarios/<uuid:user_id>/acesso",
        methods=["POST"]
    )
    @login_required
    def atualizar_acesso_usuario(user_id):
        if not is_admin():
            return redirect(url_for("home"))

        user = get_user(user_id)

        if not user:
            return _users_redirect("Usuário não encontrado.")

        # Ticket #8: o supervisor pode ser definido para qualquer um,
        # inclusive você (não mexe no acesso).
        if request.form.get("action") == "supervisor":
            supervisor_id = request.form.get("supervisor_id") or None
            supervisor = get_user(supervisor_id) if supervisor_id else None

            if supervisor_id and (
                not supervisor
                or not supervisor["is_active"]
                or supervisor["id"] == user["id"]
            ):
                return _users_redirect("Supervisor inválido.")

            update_user_supervisor(user["id"], supervisor_id)

            chosen = (
                supervisor["name"] if supervisor
                else "nenhum (admins e coordenadores aprovam)"
            )

            return _users_redirect(f"Supervisor de {user['name']}: {chosen}.")

        # Ninguém altera o próprio papel nem desativa a própria conta:
        # assim o sistema nunca fica sem administrador.
        if user["id"] == current_user_id():
            return _users_redirect(
                "Você não pode alterar o seu próprio acesso. "
                "Peça a outro administrador."
            )

        action = request.form.get("action")

        if action == "role":
            role = request.form.get("role", "").strip()

            if role not in USER_ROLES:
                return _users_redirect("Papel inválido.")

            update_user_access(user["id"], role=role)

            return _users_redirect(
                f"{user['name']} agora é {USER_ROLES[role]}. "
                "Vale a partir do próximo login."
            )

        if action in ("activate", "deactivate"):
            update_user_access(user["id"], is_active=action == "activate")

            return _users_redirect(
                f"Acesso de {user['name']} "
                f"{'reativado' if action == 'activate' else 'desativado'}."
            )

        return _users_redirect("Ação inválida.")
