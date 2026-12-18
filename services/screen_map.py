"""
Mapa das telas do sistema: a árvore usada no campo "Onde fica a tela?"
dos tickets (seleção em cascata) e no filtro por menu principal.

É a ÚNICA lista: o formulário, a validação e o filtro leem daqui.
Cada tela aponta para o endpoint Flask que a abre; o teste
tests/test_screen_map.py falha se um endpoint deixar de existir ou se
a sidebar/abas ganharem um link que não está nesta árvore. Ao criar
uma tela nova, acrescente-a aqui.

Chave de uma tela: as chaves do caminho unidas por ponto, por exemplo
"tarefas.lista.minhas". "Outro / não sei" em qualquer nível vira
"<pai>.outro" (ou só "outro" no menu principal), com o texto livre à
parte.
"""

OTHER = "outro"
OTHER_LABEL = "Outro / não sei"
SEPARATOR = " > "
MAX_NOTE_LENGTH = 200


def _screen(key, label, endpoint=None, children=None):
    return {
        "key": key,
        "label": label,
        "endpoint": endpoint,
        "children": children or [],
    }


SCREEN_TREE = [
    _screen("overview", "Overview", "home", [
        _screen("meta", "Meta Ads", "home"),
        _screen("google", "Google Ads", "overview_google"),
    ]),
    _screen("clientes", "Clientes", "clientes", [
        _screen("lista", "Lista de clientes", "clientes"),
        _screen("novo", "Novo cliente", "novo_cliente"),
        _screen("cliente", "Cliente", "editar_cliente", [
            _screen("dados", "Dados", "editar_cliente"),
            _screen("tarefas", "Tarefas", "cliente_tarefas"),
            _screen("social", "Social media", "cliente_social", [
                _screen("painel", "Painel de social media", "cliente_social"),
                _screen("gerar", "Novo cronograma (Gerar mês)", "gerar_mes_social"),
            ]),
            _screen("log", "Log de otimizações", "cliente_log"),
            _screen("relatorio", "Relatório", "relatorio_cliente"),
            _screen("meta", "Conectar Meta Ads", "selecionar_contas_meta"),
            _screen(
                "google", "Conectar Google Ads", "selecionar_contas_google_ads"
            ),
        ]),
    ]),
    _screen("tarefas", "Tarefas", "tarefas", [
        _screen("lista", "Lista", "tarefas", [
            _screen("minhas", "Minhas tarefas", "tarefas"),
            _screen("visao_lista", "Visão em lista", "tarefas"),
            _screen("kanban", "Kanban", "tarefas"),
            _screen("calendario", "Calendário", "tarefas"),
            _screen("filtros", "Filtros e busca", "tarefas"),
            _screen("nova", "Nova tarefa", "tarefas"),
            _screen("editar", "Editar tarefa", "editar_tarefa"),
        ]),
        _screen("recorrentes", "Recorrentes", "tarefas_recorrentes", [
            _screen("lista", "Lista de recorrentes", "tarefas_recorrentes"),
            _screen("editar", "Editar recorrente", "editar_recorrencia"),
        ]),
        _screen("aprovacoes", "Aprovações", "aprovacoes_tarefas"),
        _screen("sprint", "Sprint", "sprint_tarefas"),
        _screen("modelo", "Usar modelo", "iniciar_modelo_tarefa"),
        _screen("painel", "Painel", "painel_tarefas", [
            _screen("geral", "Painel da equipe", "painel_tarefas"),
            _screen("gestor", "Painel do gestor", "painel_gestor"),
        ]),
    ]),
    _screen("social", "Social media", "cronogramas_social", [
        _screen("cronogramas", "Cronogramas", "cronogramas_social", [
            _screen("kanban", "Kanban", "cronogramas_social"),
            _screen("calendario", "Calendário", "cronogramas_social"),
            _screen("lista", "Lista", "cronogramas_social"),
            _screen("aprovacao", "Fila de aprovação", "cronogramas_social"),
        ]),
        _screen("cronograma", "Cronograma", "cronograma_social"),
        _screen("conteudos", "Conteúdos", "social", [
            _screen("kanban", "Kanban", "social"),
            _screen("calendario", "Calendário", "social"),
            _screen("lista", "Lista por cliente", "social"),
            _screen("aprovacao", "Fila de aprovação", "social"),
        ]),
        _screen("peca", "Peça", "peca_social"),
        _screen("configuracoes", "Configurações", "configuracoes_social"),
    ]),
    _screen("relatorios", "Relatórios", "relatorios", [
        _screen("lista", "Lista de relatórios", "relatorios"),
        _screen("gerar", "Gerar relatório", "gerar_relatorio"),
        _screen("cliente", "Relatório do cliente", "relatorio_cliente"),
        _screen("modelo", "Modelo do relatório", "modelo_relatorio_cliente"),
    ]),
    _screen("notificacoes", "Notificações", "notificacoes"),
    _screen("agenda", "Agenda", "agenda", [
        _screen("tempo", "Tempo por cliente", "agenda"),
        _screen("tipos", "Tipos e gatilhos", "agenda_configuracoes"),
        _screen("google", "Conectar Google Agenda", "conectar_google_agenda"),
    ]),
    _screen("tickets", "Tickets", "tickets", [
        _screen("lista", "Lista e fila", "tickets"),
        _screen("novo", "Novo pedido", "novo_ticket"),
        _screen("pedido", "Detalhe do pedido", "ver_ticket"),
    ]),
    _screen("configuracoes", "Configurações", "configuracoes", [
        _screen("equipe", "Equipe e regras", "configuracoes"),
        _screen("fluxos", "Fluxos de Kanban", "fluxos_configuracoes", [
            _screen("lista", "Boards e templates", "fluxos_configuracoes"),
            _screen("template", "Editar template", "editar_template_fluxo"),
        ]),
        _screen("modelos", "Modelos de tarefa", "modelos_configuracoes", [
            _screen("lista", "Lista de modelos", "modelos_configuracoes"),
            _screen("editar", "Editar modelo", "editar_modelo_tarefa"),
        ]),
        _screen("usuarios", "Usuários e permissões", "configuracoes_usuarios"),
    ]),
    _screen("perfil", "Meu Perfil", "perfil"),
    _screen("pace", "Pace de investimento", "pace_investimento"),
    _screen("acesso", "Login e acesso", "login", [
        _screen("login", "Login", "login"),
        _screen("cadastro", "Cadastro", "register"),
        _screen("esqueci", "Esqueci a senha", "esqueci_senha"),
        _screen("redefinir", "Redefinir senha", "redefinir_senha"),
    ]),
]


def iter_screens(nodes=None, prefix=""):
    """(chave completa, tela) de toda a árvore, de cima para baixo."""
    for node in SCREEN_TREE if nodes is None else nodes:
        key = f"{prefix}{node['key']}"
        yield key, node
        yield from iter_screens(node["children"], key + ".")


def top_menus():
    """[(chave, rótulo)] do menu principal, mais o "Outro / não sei"."""
    return [(node["key"], node["label"]) for node in SCREEN_TREE] + [
        (OTHER, OTHER_LABEL)
    ]


def tree_for_js():
    """A árvore só com o que o formulário precisa (sem endpoints)."""
    def strip(nodes):
        return [
            {"key": n["key"], "label": n["label"], "children": strip(n["children"])}
            for n in nodes
        ]

    return strip(SCREEN_TREE)


def _labels(parts):
    """Rótulos do caminho, ou None se alguma chave não existir."""
    labels = []
    nodes = SCREEN_TREE

    for part in parts:
        node = next((n for n in nodes if n["key"] == part), None)

        if node is None:
            return None

        labels.append(node["label"])
        nodes = node["children"]

    return labels


def resolve_screen(key, note=""):
    """
    Valida a chave escolhida e monta o que vai para o ticket:
    {"key", "menu", "path", "note"}; None sem tela escolhida. Levanta
    ValueError com uma chave que não existe na árvore.

    O caminho é sempre montado aqui, a partir da árvore, nunca com o
    texto vindo do navegador.
    """
    key = (key or "").strip()
    note = " ".join((note or "").split())[:MAX_NOTE_LENGTH]

    if not key:
        return None

    parts = key.split(".")
    other = parts[-1] == OTHER
    known = parts[:-1] if other else parts

    labels = _labels(known)

    if labels is None or not parts[0]:
        raise ValueError(key)

    if other:
        labels.append(f"{OTHER_LABEL}: {note}" if note else OTHER_LABEL)
    else:
        note = ""

    return {
        "key": key,
        "menu": parts[0],
        "path": SEPARATOR.join(labels),
        "note": note or None,
    }
