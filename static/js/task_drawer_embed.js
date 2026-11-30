/* ============================================================
   TELA DA TAREFA DENTRO DO PAINEL LATERAL (iframe)
   Conversa com a página de fora (static/js/task_drawer.js):
     - cada formulário enviado volta para esta mesma tela (o "next"
       é ela), e avisa que algo mudou: ao fechar, a lista atualiza
       só esta tarefa;
     - "Voltar" para a lista fecha o painel;
     - outros links do app abrem na página de fora; links externos,
       numa aba nova.
   Fora de um iframe, nada disso roda.
   ============================================================ */

(function () {

    if (!document.documentElement.classList.contains("is-embedded")) {
        return;
    }

    const origin = window.location.origin;
    const DELETE_PATH = /\/tarefas\/[0-9a-f-]{36}\/excluir$/i;

    function post(type, extra) {
        try {
            window.parent.postMessage(Object.assign({ taskDrawer: type }, extra || {}), origin);
        } catch (error) {
            /* sem a página de fora: nada a fazer */
        }
    }

    document.addEventListener("submit", function (event) {
        const form = event.target;

        if (!form || (form.method || "").toLowerCase() !== "post") {
            return;
        }

        post("changed");

        /* Excluir volta para a lista: o painel fecha e a tarefa sai da lista. */
        const action = new URL(form.action || window.location.href, window.location.href);

        if (DELETE_PATH.test(action.pathname)) {
            return;
        }

        let input = form.querySelector('input[name="next"]');

        if (!input) {
            input = document.createElement("input");
            input.type = "hidden";
            input.name = "next";
            form.appendChild(input);
        }

        input.value = window.location.pathname;
    }, true);

    /* Mudanças feitas sem enviar formulário (checklist, por exemplo). */
    document.addEventListener("change", function (event) {
        if (event.target.closest && event.target.closest("[data-subtasks], .task-subtasks, .subtasks")) {
            post("changed");
        }
    }, true);

    document.addEventListener("click", function (event) {
        const link = event.target.closest && event.target.closest("a[href]");

        if (!link || event.defaultPrevented) {
            return;
        }

        const href = link.getAttribute("href");

        if (!href || href.charAt(0) === "#") {
            return;
        }

        const url = new URL(link.href, window.location.href);

        if (url.origin !== origin) {
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            return;
        }

        if (url.pathname === window.location.pathname) {
            return;
        }

        event.preventDefault();

        if (url.pathname === "/tarefas") {
            post("close");
        } else {
            post("navigate", { url: url.pathname + url.search + url.hash });
        }
    });

    post("loaded", {
        path: window.location.pathname,
        title: document.querySelector("#title") ? document.querySelector("#title").value : ""
    });
})();
