/* ============================================================
   TAREFAS: painel lateral (drawer) com os detalhes da tarefa
   Clicar numa tarefa (lista, Kanban ou calendário) abre a tela dela
   num iframe à direita, sem sair da página. O endereço ganha
   ?tarefa=<id>: recarregar ou mandar o link reabre o painel. A
   página antiga (/tarefas/<id>/editar) continua valendo sozinha.

   Ctrl/Cmd+clique ou botão do meio continuam abrindo em outra aba.
   Ao fechar, se algo mudou lá dentro, só aquela tarefa é atualizada
   na lista, sem recarregar a página.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const drawer = document.getElementById("taskDrawer");
    const page = document.getElementById("tasksPage");

    if (!drawer || !page) {
        return;
    }

    const frame = drawer.querySelector("iframe");
    const title = drawer.querySelector("[data-drawer-title]");
    const fullLink = drawer.querySelector("[data-drawer-full]");
    const loading = drawer.querySelector("[data-drawer-loading]");
    const EDIT_PATH = /^\/tarefas\/([0-9a-f-]{36})\/editar$/i;
    const UUID = /^[0-9a-f-]{36}$/i;

    let changed = false;
    let lastFocus = null;
    let openId = null;

    function setParam(id) {
        try {
            const url = new URL(window.location.href);

            if (id) {
                url.searchParams.set("tarefa", id);
            } else {
                url.searchParams.delete("tarefa");
            }

            window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
        } catch (error) {
            /* sem history: só não guarda no endereço */
        }
    }

    function open(id, hash, label) {
        lastFocus = document.activeElement;
        openId = id;
        changed = false;

        const src = "/tarefas/" + id + "/editar" + (hash || "");

        title.textContent = label || "Tarefa";
        fullLink.href = src;
        loading.hidden = false;
        frame.src = src;

        drawer.hidden = false;
        drawer.setAttribute("aria-hidden", "false");
        document.body.classList.add("task-drawer-open");

        window.requestAnimationFrame(function () {
            drawer.classList.add("is-open");
            drawer.querySelector("[data-drawer-close-button]").focus();
        });

        setParam(id);
    }

    function close(message) {
        if (drawer.hidden) {
            return;
        }

        drawer.classList.remove("is-open");
        drawer.setAttribute("aria-hidden", "true");
        document.body.classList.remove("task-drawer-open");
        setParam(null);
        const closedId = openId;
        openId = null;

        window.setTimeout(function () {
            drawer.hidden = true;
            frame.src = "about:blank";
        }, 220);

        /* A lista troca só esta tarefa, sem recarregar (tasks_list.js).
           Sem essa função (outra tela), recarrega como antes. */
        if ((message || changed) && closedId && typeof page.tasksRefresh === "function") {
            changed = false;
            page.tasksRefresh([closedId], message || null);
            return;
        }

        if (message) {
            const url = new URL(window.location.href);
            url.searchParams.set("message", message);
            window.location.assign(url.pathname + url.search);
            return;
        }

        if (changed) {
            window.location.reload();
            return;
        }

        if (lastFocus && document.body.contains(lastFocus)) {
            lastFocus.focus();
        }
    }

    /* Clique numa tarefa: abre no painel. */
    page.addEventListener("click", function (event) {
        if (event.defaultPrevented || event.button !== 0 ||
                event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
            return;
        }

        const link = event.target.closest("a[href]");

        if (!link || link.closest("#taskDrawer, .modal")) {
            return;
        }

        const url = new URL(link.href, window.location.href);
        const match = url.origin === window.location.origin && url.pathname.match(EDIT_PATH);

        if (!match) {
            return;
        }

        event.preventDefault();

        const item = link.closest("[data-task-id]");
        open(match[1], url.hash, item ? item.dataset.title : link.textContent.trim());
    });

    drawer.addEventListener("click", function (event) {
        if (event.target.closest("[data-drawer-close]")) {
            close();
        }
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && !drawer.hidden) {
            close();
        }
    });

    /* O iframe carregou: continua na tarefa ou saiu dela? */
    frame.addEventListener("load", function () {
        let location;

        try {
            location = frame.contentWindow.location;
        } catch (error) {
            return;
        }

        if (!location || location.href === "about:blank" || drawer.hidden) {
            return;
        }

        loading.hidden = true;

        const match = location.pathname.match(EDIT_PATH);

        if (match) {
            const input = frame.contentDocument.getElementById("title");

            if (input && input.value) {
                title.textContent = input.value;
            }

            if (match[1] !== openId) {
                openId = match[1];
                setParam(openId);
            }

            fullLink.href = location.pathname;
            return;
        }

        /* Saiu da tarefa (excluída, sem acesso...): fecha com o aviso. */
        const message = new URLSearchParams(location.search).get("message");
        changed = true;
        close(message || null);
    });

    window.addEventListener("message", function (event) {
        if (event.origin !== window.location.origin || !event.data || !event.data.taskDrawer) {
            return;
        }

        const type = event.data.taskDrawer;

        if (type === "changed") {
            changed = true;
        } else if (type === "close") {
            close();
        } else if (type === "navigate" && typeof event.data.url === "string" && event.data.url.charAt(0) === "/") {
            window.location.assign(event.data.url);
        }
    });

    /* ?tarefa=<id> no endereço: abre direto. */
    const wanted = new URLSearchParams(window.location.search).get("tarefa");

    if (wanted && UUID.test(wanted)) {
        const row = document.querySelector('[data-task-id="' + wanted + '"]');
        open(wanted, window.location.hash === "#comentarios" ? "#comentarios" : "", row ? row.dataset.title : "");
    }
});
