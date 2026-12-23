/* ============================================================
   SOCIAL MEDIA
   Kanban das peças e dos cronogramas (arrastar muda a etapa),
   calendários (arrastar remarca o dia da peça ou o dia de
   desenvolvimento do cronograma), abas do painel do cronograma e
   pequenos ajustes dos formulários.
   ============================================================ */

(function () {
    "use strict";

    const FETCH_HEADERS = { "X-Requested-With": "fetch" };

    function notice(id, text) {
        const box = document.getElementById(id);
        if (!box) return;
        box.textContent = text;
        box.hidden = !text;
        if (text) box.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }

    function showInfo(text) { notice("smError", ""); notice("smInfo", text); }
    function showError(text) { notice("smInfo", ""); notice("smError", text); }

    async function post(url, data) {
        const body = new FormData();
        Object.entries(data).forEach(([key, value]) => {
            if (value !== undefined && value !== null) body.append(key, value);
        });
        const response = await fetch(url, { method: "POST", body, headers: FETCH_HEADERS });
        let result = {};
        try { result = await response.json(); } catch (error) { result = {}; }
        if (!response.ok || !result.ok) {
            throw new Error(result.error || "Não foi possível salvar. Recarregue a página e tente de novo.");
        }
        return result;
    }

    /* ---------- diálogo para comentário / link ---------- */

    function askDetails({ title, hint, comment, link, required }) {
        const dialog = document.getElementById("smMoveDialog");
        if (!dialog || typeof dialog.showModal !== "function") {
            const answer = window.prompt(`${title}\n${hint}`) || "";
            if (required && !answer.trim()) return Promise.resolve(null);
            return Promise.resolve(comment ? { comment: answer } : { link: answer });
        }

        const commentBox = document.getElementById("smMoveComment");
        const linkBox = document.getElementById("smMoveLink");
        document.getElementById("smMoveTitle").textContent = title;
        document.getElementById("smMoveHint").textContent = hint;
        commentBox.hidden = !comment;
        commentBox.value = "";
        linkBox.hidden = !link;
        linkBox.value = "";

        return new Promise((resolve) => {
            dialog.addEventListener("close", function onClose() {
                dialog.removeEventListener("close", onClose);
                if (dialog.returnValue !== "ok") return resolve(null);
                if (comment && required && !commentBox.value.trim()) return resolve(null);
                resolve({ comment: commentBox.value.trim(), link: linkBox.value.trim() });
            });
            dialog.showModal();
            (comment ? commentBox : linkBox).focus();
        });
    }

    /* ---------- Kanban de cronogramas ---------- */

    function setupCalendarKanban(board) {
        let dragged = null;

        board.addEventListener("dragstart", (event) => {
            const card = event.target.closest(".sm-card[draggable=true]");
            if (!card) return;
            dragged = card;
            card.classList.add("is-dragging");
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", card.dataset.calendarId);
        });

        board.addEventListener("dragend", () => {
            if (dragged) dragged.classList.remove("is-dragging");
            board.querySelectorAll(".is-drop-target").forEach((el) => el.classList.remove("is-drop-target"));
            dragged = null;
        });

        board.addEventListener("dragover", (event) => {
            const column = event.target.closest("[data-column-status]");
            if (!column || !dragged) return;
            event.preventDefault();
            board.querySelectorAll(".is-drop-target").forEach((el) => {
                if (el !== column) el.classList.remove("is-drop-target");
            });
            column.classList.add("is-drop-target");
        });

        board.addEventListener("drop", async (event) => {
            const column = event.target.closest("[data-column-status]");
            if (!column || !dragged) return;
            event.preventDefault();
            column.classList.remove("is-drop-target");

            const card = dragged;
            const from = card.dataset.calendarStatus;
            const to = column.dataset.columnStatus;
            if (from === to) return;

            if (to !== "to_develop" && card.dataset.hasOwner !== "1") {
                showError("Defina o responsável pelo cronograma (Detalhes) antes de tirá-lo de \"Falta desenvolver\".");
                return;
            }
            if (from === "client" && to !== "adjusting" && to !== "approved") {
                showError("De \"Em aprovação pelo cliente\" o cronograma só vai para \"Em ajuste\" ou \"Aprovado\".");
                return;
            }
            if (to === "adjusting" && from !== "client") {
                showError("Só cronogramas que estão com o cliente vão para \"Em ajuste\".");
                return;
            }

            const data = { status: to };

            if (to === "adjusting") {
                const answer = await askDetails({
                    title: "Cliente pediu ajuste",
                    hint: "O que o cliente pediu? Fica registrado no histórico do cronograma.",
                    comment: true,
                    required: true,
                });
                if (!answer) return;
                data.comment = answer.comment;
            } else if (from === "internal_review" && to === "developing") {
                const answer = await askDetails({
                    title: "Devolver para Em desenvolvimento",
                    hint: "O que precisa mudar? (opcional) Fica registrado no histórico.",
                    comment: true,
                });
                if (!answer) return;
                data.comment = answer.comment;
            }

            try {
                const result = await post(`/social/cronogramas/${card.dataset.calendarId}/mover`, data);
                column.querySelector("[data-column-cards]").appendChild(card);
                card.dataset.calendarStatus = result.status;
                const color = column.style.getPropertyValue("--stage");
                if (color) card.style.setProperty("--stage", color);
                updateCounts(board);
                const name = card.querySelector(".sm-card-client").textContent;
                showInfo(`${name}: ${result.status_label}.`);
            } catch (error) {
                showError(error.message);
            }
        });
    }

    /* ---------- Kanban das peças ---------- */

    function setupKanban(board) {
        let dragged = null;

        board.addEventListener("dragstart", (event) => {
            const card = event.target.closest(".sm-card[draggable=true]");
            if (!card) return;
            dragged = card;
            card.classList.add("is-dragging");
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", card.dataset.postId);
        });

        board.addEventListener("dragend", () => {
            if (dragged) dragged.classList.remove("is-dragging");
            board.querySelectorAll(".is-drop-target").forEach((el) => el.classList.remove("is-drop-target"));
            dragged = null;
        });

        board.addEventListener("dragover", (event) => {
            const column = event.target.closest("[data-column-status]");
            if (!column || !dragged) return;
            event.preventDefault();
            board.querySelectorAll(".is-drop-target").forEach((el) => {
                if (el !== column) el.classList.remove("is-drop-target");
            });
            column.classList.add("is-drop-target");
        });

        board.addEventListener("drop", async (event) => {
            const column = event.target.closest("[data-column-status]");
            if (!column || !dragged) return;
            event.preventDefault();
            column.classList.remove("is-drop-target");

            const card = dragged;
            const from = card.dataset.postStatus;
            const to = column.dataset.columnStatus;
            if (from === to) return;

            const data = { status: to };

            if (to === "recording" && card.dataset.postFormat !== "video") {
                showError("Gravação é só para vídeo; esta peça vai direto para Design e edição.");
                return;
            }

            if (from === "client" && to !== "adjustments" && to !== "approved" && to !== "scheduled") {
                showError("De \"Com o cliente\" a peça só vai para Ajustes, Aprovado ou Programado.");
                return;
            }

            if (to === "adjustments") {
                const answer = await askDetails({
                    title: from === "internal_review" ? "Reprovar: pedir ajuste" : "Cliente pediu ajuste",
                    hint: from === "internal_review"
                        ? "O que precisa mudar? Vira a tarefa de ajuste para quem faz a peça."
                        : "O que o cliente pediu? Fica registrado no histórico da peça.",
                    comment: true,
                    required: true,
                });
                if (!answer) return;
                data.comment = answer.comment;
            }

            if (to === "published") {
                const answer = await askDetails({
                    title: "Publicado",
                    hint: "Link do post publicado (opcional). A data de hoje fica como data real de publicação.",
                    link: true,
                });
                if (!answer) return;
                data.link = answer.link;
            }

            if (from === "pauta" && card.dataset.calendarApproved !== "1") {
                const ok = window.confirm(
                    "O cronograma deste mês ainda não foi aprovado pelo cliente. Tirar a peça da Pauta mesmo assim?"
                );
                if (!ok) return;
            }

            try {
                const result = await post(`/social/pecas/${card.dataset.postId}/mover`, data);
                if (result.task_url) { window.location.href = result.task_url; return; }
                const target = column.querySelector("[data-column-cards]");
                target.appendChild(card);
                card.dataset.postStatus = result.status;
                updateCounts(board);

                const parts = [`${card.querySelector(".sm-card-code").textContent} → ${result.status_label}.`];
                if (result.tasks) parts.push(`${result.tasks} tarefa(s) criada(s) em Tarefas.`);
                if (result.warning) parts.push(result.warning);
                showInfo(parts.join(" "));

                if (result.rounds) {
                    let badge = card.querySelector(".sm-badge-rounds");
                    if (!badge) {
                        badge = document.createElement("span");
                        badge.className = "sm-badge sm-badge-rounds";
                        badge.title = "Rodadas de ajuste com o cliente";
                        card.querySelector(".sm-card-badges").prepend(badge);
                    }
                    badge.innerHTML = `<i class="bi bi-arrow-repeat"></i> ${result.rounds}`;
                }
            } catch (error) {
                showError(error.message);
            }
        });
    }

    function updateCounts(board) {
        board.querySelectorAll("[data-column-status]").forEach((column) => {
            const count = column.querySelectorAll(".sm-card").length;
            const label = column.querySelector("[data-column-count]");
            if (label) label.textContent = count;
        });
    }

    /* ---------- Calendário ---------- */

    function updateDayCounts(grid) {
        grid.querySelectorAll("[data-day]").forEach((day) => {
            const head = day.querySelector(".sm-day-head");
            if (!head) return;
            const count = day.querySelectorAll(".sm-chip").length;
            let badge = head.querySelector(".sm-day-count");
            if (!count) { if (badge) badge.remove(); return; }
            if (!badge) {
                badge = document.createElement("span");
                badge.className = "sm-day-count";
                badge.title = "Cronogramas para desenvolver";
                head.appendChild(badge);
            }
            badge.textContent = count;
        });
    }

    function setupCalendar(grid) {
        const isCalendar = grid.dataset.kind === "calendar";
        let dragged = null;

        grid.addEventListener("dragstart", (event) => {
            const chip = event.target.closest(".sm-chip[draggable=true]");
            if (!chip) return;
            dragged = chip;
            chip.classList.add("is-dragging");
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", chip.dataset.postId || chip.dataset.calendarId);
        });

        grid.addEventListener("dragend", () => {
            if (dragged) dragged.classList.remove("is-dragging");
            grid.querySelectorAll(".is-drop-target").forEach((el) => el.classList.remove("is-drop-target"));
            dragged = null;
        });

        grid.addEventListener("dragover", (event) => {
            const day = event.target.closest("[data-day]");
            if (!day || !dragged) return;
            event.preventDefault();
            grid.querySelectorAll(".is-drop-target").forEach((el) => {
                if (el !== day) el.classList.remove("is-drop-target");
            });
            day.classList.add("is-drop-target");
        });

        grid.addEventListener("drop", async (event) => {
            const day = event.target.closest("[data-day]");
            if (!day || !dragged) return;
            event.preventDefault();
            day.classList.remove("is-drop-target");
            const chip = dragged;
            if (chip.parentElement === day) return;

            const [y, m, d] = day.dataset.day.split("-");
            try {
                if (isCalendar) {
                    await post(`/social/cronogramas/${chip.dataset.calendarId}/dia`, { date: day.dataset.day });
                    day.appendChild(chip);
                    updateDayCounts(grid);
                    showInfo(`Dia de desenvolvimento: ${d}/${m}/${y}.`);
                } else {
                    const result = await post(`/social/pecas/${chip.dataset.postId}/remarcar`, { date: day.dataset.day });
                    day.appendChild(chip);
                    showInfo(`${result.code} remarcada para ${d}/${m}/${y}.`);
                }
            } catch (error) {
                showError(error.message);
            }
        });
    }

    /* ---------- Formulários ---------- */

    function setupCollabPicker() {
        document.querySelectorAll("[data-collab-picker]").forEach((field) => {
            const search = field.querySelector(".sm-collab-search");
            const results = field.querySelector(".sm-collab-results");
            const chips = field.querySelector(".sm-collab-chips");
            if (!search || !results) return;
            const clientSelect = document.getElementById("f-client");
            const plain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
            const mainId = () => (clientSelect ? clientSelect.value : field.dataset.main) || "";
            const chosen = () => new Set([...chips.querySelectorAll("[data-id]")].map((chip) => chip.dataset.id));
            let active = -1;

            const visible = () => [...results.querySelectorAll("button")].filter((b) => !b.parentElement.hidden);
            const highlight = (index) => {
                const items = visible();
                items.forEach((b, i) => b.classList.toggle("is-active", i === index));
                active = index;
                if (items[index]) items[index].scrollIntoView({ block: "nearest" });
            };
            const render = () => {
                const query = plain(search.value.trim());
                const taken = chosen();
                let shown = 0;
                results.querySelectorAll("button").forEach((button) => {
                    const ok = button.dataset.id !== mainId() && !taken.has(button.dataset.id)
                        && plain(button.dataset.name).includes(query);
                    button.parentElement.hidden = !ok;
                    if (ok) shown += 1;
                });
                results.hidden = !shown;
                highlight(shown ? 0 : -1);
            };
            const changed = () => field.closest("form")?.dispatchEvent(new Event("input", { bubbles: true }));
            const add = (button) => {
                const chip = document.createElement("span");
                chip.className = "sm-collab-chip";
                chip.dataset.id = button.dataset.id;
                const hidden = document.createElement("input");
                hidden.type = "hidden"; hidden.name = "collab_ids"; hidden.value = button.dataset.id;
                const remove = document.createElement("button");
                remove.type = "button"; remove.className = "sm-collab-remove";
                remove.setAttribute("aria-label", "Tirar " + button.dataset.name);
                remove.innerHTML = "&times;";
                chip.append(hidden, document.createTextNode(button.dataset.name), remove);
                chips.append(chip);
                search.value = "";
                results.hidden = true;
                search.focus();
                changed();
            };

            search.addEventListener("input", render);
            search.addEventListener("focus", render);
            search.addEventListener("keydown", (event) => {
                const items = visible();
                if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                    event.preventDefault();
                    if (results.hidden) { render(); return; }
                    const step = event.key === "ArrowDown" ? 1 : -1;
                    highlight((active + step + items.length) % items.length);
                } else if (event.key === "Enter") {
                    event.preventDefault();
                    if (!results.hidden && items[active]) add(items[active]);
                } else if (event.key === "Escape") {
                    results.hidden = true;
                } else if (event.key === "Backspace" && !search.value) {
                    const last = chips.querySelector(".sm-collab-chip:last-child");
                    if (last) { last.remove(); changed(); }
                }
            });
            results.addEventListener("mousedown", (event) => event.preventDefault());
            results.addEventListener("click", (event) => {
                const button = event.target.closest("button[data-id]");
                if (button) add(button);
            });
            chips.addEventListener("click", (event) => {
                const remove = event.target.closest(".sm-collab-remove");
                if (!remove) return;
                remove.closest(".sm-collab-chip").remove();
                changed();
            });
            search.addEventListener("blur", () => { results.hidden = true; });
            field.querySelector(".sm-collab-box").addEventListener("click", (event) => {
                if (event.target === event.currentTarget || event.target === chips) search.focus();
            });
            if (clientSelect) clientSelect.addEventListener("change", () => {
                chips.querySelectorAll(".sm-collab-chip").forEach((chip) => {
                    if (chip.dataset.id === clientSelect.value) chip.remove();
                });
            });
        });
    }

    function setupFormatToggle() {
        const select = document.querySelector("[data-format-select]");
        if (!select) return;
        const sync = () => {
            document.querySelectorAll("[data-video-only]").forEach((el) => {
                el.hidden = select.value !== "video";
            });
        };
        select.addEventListener("change", sync);
        sync();
    }

    function setupGenerateForm() {
        const form = document.querySelector("[data-generate-form]");
        if (!form) return;
        const month = form.querySelector("[name=competence]");
        const warning = form.querySelector("[data-existing-warning]");
        const existing = (month.dataset.existing || "").split(",").filter(Boolean);
        const duplicate = form.querySelector("[data-duplicate]");
        const counts = form.querySelector("[data-counts-panel]");

        const sync = () => {
            warning.hidden = !existing.includes(month.value);
            counts.classList.toggle("is-muted", duplicate.checked);
        };
        month.addEventListener("input", sync);
        duplicate.addEventListener("change", sync);
        sync();
    }

    /* ---------- Painel lateral do cronograma ---------- */

    function setupSideTabs() {
        document.querySelectorAll("[data-side-tabs]").forEach((box) => {
            box.addEventListener("click", (event) => {
                const tab = event.target.closest("[data-tab]");
                if (!tab) return;
                box.querySelectorAll("[data-tab]").forEach((el) => {
                    const active = el === tab;
                    el.classList.toggle("active", active);
                    el.setAttribute("aria-selected", active ? "true" : "false");
                });
                box.querySelectorAll("[data-pane]").forEach((pane) => {
                    pane.hidden = pane.dataset.pane !== tab.dataset.tab;
                });
            });
        });
    }

    /* Menus (botão de etapa, Novo cronograma): fecha ao clicar fora. */
    function setupMenus() {
        document.addEventListener("click", (event) => {
            document.querySelectorAll("details.sm-stage-menu[open], details.sm-popover[open]").forEach((menu) => {
                if (!menu.contains(event.target)) menu.removeAttribute("open");
            });
        });
    }

    /* ---------- Lista por cliente: edição direto na tabela ---------- */

    async function askStatusDetails(row, from, to) {
        const data = { status: to };

        if (to === "recording" && row.dataset.postFormat !== "video") {
            showError("Gravação é só para vídeo; esta peça vai direto para Design e edição.");
            return null;
        }
        if (from === "client" && to !== "adjustments" && to !== "approved" && to !== "scheduled") {
            showError("De \"Com o cliente\" a peça só vai para Ajustes, Aprovado ou Programado.");
            return null;
        }
        if (to === "adjustments") {
            const answer = await askDetails({
                title: from === "internal_review" ? "Reprovar: pedir ajuste" : "Cliente pediu ajuste",
                hint: from === "internal_review"
                    ? "O que precisa mudar? Vira a tarefa de ajuste para quem faz a peça."
                    : "O que o cliente pediu? Fica registrado no histórico da peça.",
                comment: true,
                required: true,
            });
            if (!answer) return null;
            data.comment = answer.comment;
        }
        if (to === "published") {
            const answer = await askDetails({
                title: "Publicado",
                hint: "Link do post publicado (opcional). A data de hoje fica como data real de publicação.",
                link: true,
            });
            if (!answer) return null;
            data.link = answer.link;
        }
        if (from === "pauta" && row.dataset.calendarApproved !== "1") {
            const ok = window.confirm(
                "O cronograma deste mês ainda não foi aprovado pelo cliente. Tirar a peça da Pauta mesmo assim?"
            );
            if (!ok) return null;
        }
        return data;
    }

    function setupInlineTable(table) {
        async function save(control) {
            const row = control.closest("[data-inline-post]");
            const field = control.dataset.field;
            const value = control.value;
            const saved = control.dataset.saved || "";
            if (value === saved || control.classList.contains("is-saving")) return;

            const code = row.querySelector("[data-inline-code]");
            control.classList.add("is-saving");
            control.classList.remove("is-saved", "is-error");

            try {
                if (field === "status") {
                    const data = await askStatusDetails(row, saved, value);
                    if (!data) {
                        control.value = saved;
                        return;
                    }
                    const result = await post(`/social/pecas/${row.dataset.inlinePost}/mover`, data);
                    if (result.task_url) { window.location.href = result.task_url; return; }
                    control.value = result.status;
                    control.dataset.saved = result.status;
                    const option = control.selectedOptions[0];
                    if (option) control.style.setProperty("--stage", option.dataset.color);
                    const parts = [`${code.textContent} → ${result.status_label}.`];
                    if (result.tasks) parts.push(`${result.tasks} tarefa(s) criada(s) em Tarefas.`);
                    if (result.warning) parts.push(result.warning);
                    showInfo(parts.join(" "));
                } else {
                    const result = await post(`/social/pecas/${row.dataset.inlinePost}/campo`, { field, value });
                    const fresh = result[field] ?? value;
                    control.value = fresh;
                    control.dataset.saved = fresh;
                    if (field === "format") row.dataset.postFormat = result.format;
                    if (result.moved) {
                        code.textContent = result.code;
                        showInfo(`A peça mudou de mês e agora é ${result.code}. Recarregue a página para ver na semana certa.`);
                    }
                }
                control.classList.add("is-saved");
                setTimeout(() => control.classList.remove("is-saved"), 1500);
            } catch (error) {
                control.value = saved;
                control.classList.add("is-error");
                showError(`${code.textContent}: ${error.message}`);
            } finally {
                control.classList.remove("is-saving");
            }
        }

        table.addEventListener("change", (event) => {
            const control = event.target.closest("select.sm-inline");
            if (control) save(control);
        });

        table.addEventListener("focusout", (event) => {
            const control = event.target.closest("input.sm-inline");
            if (control) save(control);
        });

        table.addEventListener("keydown", (event) => {
            const control = event.target.closest("input.sm-inline");
            if (!control) return;
            if (event.key === "Enter") {
                event.preventDefault();
                control.blur();
            } else if (event.key === "Escape") {
                control.value = control.dataset.saved || "";
                control.blur();
            }
        });
    }

    /* ---------- Lista por cliente: largura das colunas (arrastar) ---------- */

    const WIDTHS_KEY = "smListColumnWidths";
    const MIN_WIDTH = 60;

    function setupColumnResize(page) {
        let saved = {};
        try { saved = JSON.parse(localStorage.getItem(WIDTHS_KEY) || "{}"); } catch (error) { saved = {}; }
        Object.entries(saved).forEach(([col, width]) => {
            page.style.setProperty(`--w-${col}`, `${width}px`);
        });

        page.addEventListener("mousedown", (event) => {
            const handle = event.target.closest("[data-resize]");
            if (!handle) return;
            event.preventDefault();
            const col = handle.dataset.resize;
            const startX = event.clientX;
            const startWidth = handle.parentElement.getBoundingClientRect().width;
            handle.classList.add("is-active");
            document.body.classList.add("sm-resizing");

            function onMove(moveEvent) {
                const width = Math.max(MIN_WIDTH, Math.round(startWidth + moveEvent.clientX - startX));
                page.style.setProperty(`--w-${col}`, `${width}px`);
                saved[col] = width;
            }
            function onUp() {
                document.removeEventListener("mousemove", onMove);
                document.removeEventListener("mouseup", onUp);
                handle.classList.remove("is-active");
                document.body.classList.remove("sm-resizing");
                try { localStorage.setItem(WIDTHS_KEY, JSON.stringify(saved)); } catch (error) { /* sem espaço */ }
            }
            document.addEventListener("mousemove", onMove);
            document.addEventListener("mouseup", onUp);
        });

        // Duplo clique na borda volta a coluna ao tamanho padrão.
        page.addEventListener("dblclick", (event) => {
            const handle = event.target.closest("[data-resize]");
            if (!handle) return;
            page.style.removeProperty(`--w-${handle.dataset.resize}`);
            delete saved[handle.dataset.resize];
            try { localStorage.setItem(WIDTHS_KEY, JSON.stringify(saved)); } catch (error) { /* sem espaço */ }
        });
    }

    /* ---------- Chat interno: Ctrl+Enter envia, abre na última mensagem ---------- */

    function setupChat() {
        document.querySelectorAll("[data-sm-chat-list]").forEach((list) => {
            list.scrollTop = list.scrollHeight;
        });
        document.querySelectorAll("[data-sm-chat-form]").forEach((form) => {
            const box = form.querySelector("textarea");
            box.addEventListener("keydown", (event) => {
                if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                    event.preventDefault();
                    if (box.value.trim()) form.requestSubmit();
                }
            });
            form.addEventListener("submit", () => {
                const button = form.querySelector("button");
                if (button) button.disabled = true;
            });
        });
        if (window.location.hash === "#chat") {
            const box = document.querySelector("[data-sm-chat-form] textarea");
            if (box) box.focus();
        }
    }

    /* ---------- Feed do cronograma: Instagram embutido, Drive e popup ---------- */

    // Post do Instagram embutido (feed e miniaturas): o embed tem 400px de
    // largura; escala para o tamanho do quadro.
    // O Instagram avisa a página quando o post aparece (MOUNTED/MEASURE).
    // Post que ele se recusa a mostrar (música, collab...) só manda LOADING:
    // sem o aviso em alguns segundos, troca pelo criativo do Drive.
    const igMounted = new WeakSet();
    window.addEventListener("message", (event) => {
        let host = "";
        try { host = new URL(event.origin).hostname; } catch (error) { return; }
        if (!/(^|\.)instagram\.com$/.test(host)) return;
        let data = event.data;
        if (typeof data === "string") {
            try { data = JSON.parse(data); } catch (error) { return; }
        }
        if (data && (data.type === "MOUNTED" || data.type === "MEASURE") && event.source) {
            igMounted.add(event.source);
            // Prévia da peça: o quadro fica da altura do post.
            const height = data.details && Number(data.details.height);
            if (data.type === "MEASURE" && height > 100) {
                document.querySelectorAll(".sm-preview-ig iframe").forEach((frame) => {
                    if (frame.contentWindow === event.source) frame.style.height = `${Math.ceil(height)}px`;
                });
            }
        }
    });

    function watchInstagram(frame, onFail) {
        let done = false;
        frame.addEventListener("load", () => {
            setTimeout(() => {
                if (done || !frame.isConnected) return;
                done = true;
                if (!igMounted.has(frame.contentWindow)) onFail();
            }, 8000);
        }, { once: true });
    }

    function setupInstagramFallbacks() {
        document.querySelectorAll("[data-ig-fallback]").forEach((box) => {
            const frame = box.querySelector("iframe");
            if (!frame) return;
            watchInstagram(frame, () => {
                const thumb = box.dataset.igFallback;
                box.classList.add("is-ig-fallback");
                box.title = "O Instagram não deixa mostrar este post aqui: mostrando o criativo do Drive.";
                box.innerHTML = "";
                if (thumb) {
                    const img = document.createElement("img");
                    img.src = thumb;
                    img.alt = "";
                    img.referrerPolicy = "no-referrer";
                    box.appendChild(img);
                } else {
                    box.innerHTML = '<i class="bi bi-folder2-open"></i>';
                }
                const cell = box.closest(".sm-feed-cell");
                if (cell) {
                    cell.classList.remove("is-embed");
                    cell.setAttribute("role", "button");
                    cell.tabIndex = 0;
                }
            });
        });
    }

    function setupInstagramEmbeds() {
        setupInstagramFallbacks();
        const embeds = document.querySelectorAll(".sm-feed-embed");
        if (!embeds.length || !("ResizeObserver" in window)) return;
        const observer = new ResizeObserver((entries) => {
            entries.forEach((entry) => {
                entry.target.style.setProperty("--ig-scale", entry.contentRect.width / 400);
            });
        });
        embeds.forEach((el) => observer.observe(el));
    }

    function setupFeed(feed) {
        let items = [];
        try { items = JSON.parse(document.getElementById("smFeedData").textContent); } catch (error) { items = []; }


        // Miniatura do Drive sem acesso: volta para o quadro com o título.
        feed.querySelectorAll("[data-feed-thumb]").forEach((img) => {
            img.addEventListener("error", () => {
                img.closest(".sm-feed-cell").classList.add("is-empty");
                img.remove();
            });
        });

        const dialog = document.getElementById("smPreviewDialog");
        if (!dialog || !items.length) return;
        const media = dialog.querySelector("[data-preview-media]");
        let current = 0;

        function el(tag, attrs) {
            const node = document.createElement(tag);
            Object.entries(attrs || {}).forEach(([key, value]) => node.setAttribute(key, value));
            return node;
        }

        function show(index, useFallback) {
            current = index;
            const item = items[index];
            let preview = item.preview || {};
            if (useFallback && preview.fallback) preview = preview.fallback;
            media.innerHTML = "";

            if (preview.kind === "instagram" || preview.kind === "drive" || preview.kind === "folder") {
                const frame = el("iframe", {
                    src: preview.embed_full,
                    allow: "autoplay; encrypted-media; picture-in-picture; fullscreen",
                    allowfullscreen: "",
                    title: `Criativo ${item.code}`,
                });
                if (preview.kind === "instagram") {
                    frame.className = "is-instagram";
                    if (preview.fallback) {
                        watchInstagram(frame, () => {
                            if (current === index && dialog.open) show(index, true);
                        });
                    }
                }
                media.appendChild(frame);
            } else if (preview.kind === "video") {
                media.appendChild(el("video", Object.assign(
                    { src: preview.src, controls: "", playsinline: "" },
                    preview.thumb ? { poster: preview.thumb } : {}
                )));
            } else if (preview.kind === "image") {
                media.appendChild(el("img", { src: preview.thumb, alt: item.title || item.code }));
            } else {
                const empty = el("div", { class: "sm-preview-empty" });
                empty.innerHTML = '<i class="bi bi-image"></i>';
                empty.append(preview.open
                    ? "Este link não dá para mostrar aqui. Use o botão ao lado para abrir."
                    : "Ainda sem arquivo. Coloque o link do Google Drive no criativo ou o link do post do Instagram.");
                media.appendChild(empty);
            }

            const status = dialog.querySelector("[data-preview-status]");
            status.textContent = item.status_label;
            status.style.setProperty("--stage", item.status_color);
            dialog.querySelector("[data-preview-code]").textContent = item.code;
            dialog.querySelector("[data-preview-meta]").textContent = `${item.date} · ${item.format_label}`;
            dialog.querySelector("[data-preview-title]").textContent = item.title;
            const caption = dialog.querySelector("[data-preview-caption]");
            caption.textContent = item.caption || "Sem legenda ainda.";
            caption.classList.toggle("is-empty", !item.caption);
            dialog.querySelector("[data-preview-url]").href = item.url;

            const open = dialog.querySelector("[data-preview-open]");
            open.hidden = !preview.open;
            if (preview.open) {
                open.href = preview.open;
                open.innerHTML = preview.kind === "instagram"
                    ? '<i class="bi bi-instagram"></i> Abrir no Instagram'
                    : '<i class="bi bi-box-arrow-up-right"></i> Abrir o arquivo';
            }

            dialog.querySelector(".is-prev").disabled = index === 0;
            dialog.querySelector(".is-next").disabled = index === items.length - 1;
        }

        function open(index) {
            show(index);
            if (!dialog.open) dialog.showModal();
        }

        feed.addEventListener("click", (event) => {
            const button = event.target.closest("[data-feed-open]");
            const cell = event.target.closest("[data-feed-index]");
            if (button) open(Number(button.dataset.feedOpen));
            else if (cell && !cell.classList.contains("is-embed")) open(Number(cell.dataset.feedIndex));
        });
        feed.addEventListener("keydown", (event) => {
            const cell = event.target.closest("[data-feed-index][role=button]");
            if (cell && (event.key === "Enter" || event.key === " ")) {
                event.preventDefault();
                open(Number(cell.dataset.feedIndex));
            }
        });

        dialog.addEventListener("click", (event) => {
            if (event.target === dialog || event.target.closest("[data-preview-close]")) dialog.close();
            const step = event.target.closest("[data-preview-step]");
            if (step && !step.disabled) show(current + Number(step.dataset.previewStep));
        });
        dialog.addEventListener("keydown", (event) => {
            if (event.key === "ArrowLeft" && current > 0) show(current - 1);
            if (event.key === "ArrowRight" && current < items.length - 1) show(current + 1);
        });
        // Fechar para o vídeo que estiver tocando.
        dialog.addEventListener("close", () => { media.innerHTML = ""; });
    }

    /* ---------- Botão de etapa: Publicado pede o link do post ---------- */

    function setupAskLink() {
        document.addEventListener("submit", async (event) => {
            const form = event.target.closest("form[data-ask-link]");
            if (!form || form.dataset.linkAsked) return;
            event.preventDefault();
            const answer = await askDetails({
                title: "Publicado",
                hint: "Cole o link do post no Instagram (opcional). Com ele, o feed do cronograma mostra o post de verdade.",
                link: true,
            });
            if (!answer) return;
            let field = form.querySelector("input[name=link]");
            if (!field) {
                field = document.createElement("input");
                field.type = "hidden";
                field.name = "link";
                form.appendChild(field);
            }
            field.value = answer.link || "";
            form.dataset.linkAsked = "1";
            form.submit();
        });
    }

    /* ---------- Peça: avisa antes de sair com alterações sem salvar ---------- */

    function setupUnsavedGuard() {
        const form = document.getElementById("smPostForm");
        if (!form) return;

        const snapshot = () => new URLSearchParams(new FormData(form)).toString();
        let saved = snapshot();
        let leaving = false;
        const isDirty = () => !leaving && snapshot() !== saved;

        const dialog = document.createElement("dialog");
        dialog.className = "sm-dialog";
        dialog.innerHTML =
            '<form method="dialog" class="sm-dialog-form">' +
            "<h2>Deseja salvar?</h2>" +
            '<p class="sm-hint">Você alterou esta peça e ainda não salvou.</p>' +
            '<div class="sm-dialog-actions">' +
            '<button value="cancel" class="btn btn-light">Cancelar</button>' +
            '<button value="discard" class="btn btn-light">Sair sem salvar</button>' +
            '<button value="save" class="btn btn-primary">Sim, salvar</button>' +
            "</div></form>";
        document.body.appendChild(dialog);

        const ask = () => new Promise((resolve) => {
            dialog.returnValue = "cancel";
            dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true });
            dialog.showModal();
        });

        async function save() {
            const response = await fetch(form.action || window.location.href, {
                method: "POST",
                body: new FormData(form),
                credentials: "same-origin",
            });
            if (response.ok && response.redirected) {
                saved = snapshot();
                return true;
            }
            // Erro de validação: envia o formulário de verdade para mostrar o erro.
            leaving = true;
            form.submit();
            return false;
        }

        async function guard(proceed) {
            const choice = await ask();
            if (choice === "cancel") return;
            if (choice === "save" && !(await save())) return;
            if (choice === "discard") leaving = true;
            proceed();
        }

        form.addEventListener("submit", () => { leaving = true; });

        document.addEventListener("submit", (event) => {
            const other = event.target;
            if (other === form || other.method === "dialog" || !isDirty()) return;
            event.preventDefault();
            event.stopImmediatePropagation();
            const submitter = event.submitter;
            guard(() => {
                leaving = true;
                other.requestSubmit(submitter && submitter.form === other ? submitter : undefined);
            });
        }, true);

        document.addEventListener("click", (event) => {
            const link = event.target.closest("a[href]");
            if (!link || event.defaultPrevented || event.button !== 0) return;
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            if (link.target && link.target !== "_self") return;
            if (link.hasAttribute("download") || link.getAttribute("href").startsWith("#")) return;
            if (!isDirty()) return;
            event.preventDefault();
            guard(() => {
                leaving = true;
                window.location.href = link.href;
            });
        }, true);

        // Voltar do navegador, fechar a aba, recarregar: aviso padrão do navegador.
        window.addEventListener("beforeunload", (event) => {
            if (!isDirty()) return;
            event.preventDefault();
            event.returnValue = "";
        });
    }

    /* ---------- Kanban: clicar no fundo e arrastar rola as colunas ---------- */

    function setupDragScroll(board) {
        const SKIP = ".sm-card, .sm-chip, a, button, input, select, textarea, summary, label, [contenteditable]";
        let start = null;

        board.addEventListener("mousedown", (event) => {
            if (event.button !== 0 || event.target.closest(SKIP)) return;
            if (board.scrollWidth <= board.clientWidth) return;
            start = { x: event.clientX, left: board.scrollLeft, moved: false };
        });
        window.addEventListener("mousemove", (event) => {
            if (!start) return;
            const dx = event.clientX - start.x;
            if (!start.moved && Math.abs(dx) < 4) return;
            if (!start.moved) {
                start.moved = true;
                board.classList.add("is-drag-scrolling");
            }
            event.preventDefault();
            board.scrollLeft = start.left - dx;
        });
        window.addEventListener("mouseup", () => {
            if (!start) return;
            start = null;
            board.classList.remove("is-drag-scrolling");
        });
    }

    /* ---------- Caixas de texto: colar com parágrafos e crescer com o conteúdo ---------- */

    // HTML colado (Word, Google Docs, páginas, alguns PDFs) vira texto com
    // as quebras de linha e os parágrafos do original.
    // Leitor de PDF (PDF.js, Edge, Firefox): cada linha é um trecho com
    // posição na página. Linhas próximas são o mesmo parágrafo; um espaço
    // maior que o normal entre elas começa outro parágrafo.
    function positionedText(doc) {
        const pieces = [];
        doc.body.querySelectorAll("[style*='top']").forEach((el) => {
            const match = /(?:^|;)\s*top\s*:\s*(-?[\d.]+)/i.exec(el.getAttribute("style") || "");
            const text = (el.textContent || "").replace(/\s+/g, " ");
            if (!match || !text.trim() || el.querySelector("[style*='top']")) return;
            pieces.push({ top: parseFloat(match[1]), text });
        });
        if (pieces.length < 3) return "";

        const lines = [];
        pieces.forEach((piece) => {
            const last = lines[lines.length - 1];
            if (last && Math.abs(piece.top - last.top) < 2) last.text += piece.text;
            else lines.push({ top: piece.top, text: piece.text });
        });
        if (lines.length < 2) return "";

        const gaps = [];
        for (let i = 1; i < lines.length; i += 1) {
            const gap = lines[i].top - lines[i - 1].top;
            if (gap > 0) gaps.push(gap);
        }
        // Espaço normal entre linhas do mesmo parágrafo: o menor que aparece.
        const normal = gaps.length ? Math.min(...gaps) : 0;

        let out = lines[0].text.trim();
        for (let i = 1; i < lines.length; i += 1) {
            const gap = lines[i].top - lines[i - 1].top;
            const newParagraph = gap < 0 || (normal && gap > normal * 1.3);
            out += (newParagraph ? "\n" : " ") + lines[i].text.trim();
        }
        return out.replace(/ +/g, " ").trim();
    }

    function htmlToText(html) {
        const doc = new DOMParser().parseFromString(html, "text/html");
        // Link copiado: "texto (endereço)", para não perder o endereço.
        doc.body.querySelectorAll("a[href^='http']").forEach((link) => {
            const href = link.getAttribute("href");
            if (href && !(link.textContent || "").includes(href)) {
                link.appendChild(doc.createTextNode(` (${href})`));
            }
        });
        const positioned = positionedText(doc);
        if (positioned) return positioned;
        const BLOCKS = new Set(["P", "DIV", "LI", "H1", "H2", "H3", "H4", "H5", "H6", "TR", "BLOCKQUOTE", "PRE", "SECTION", "ARTICLE"]);
        let out = "";

        function walk(node) {
            if (node.nodeType === Node.TEXT_NODE) {
                out += node.nodeValue.replace(/\s+/g, " ");
                return;
            }
            if (node.nodeType !== Node.ELEMENT_NODE) return;
            if (node.tagName === "BR") { out += "\n"; return; }
            if (node.tagName === "STYLE" || node.tagName === "SCRIPT") return;
            const block = BLOCKS.has(node.tagName);
            if (block && out && !out.endsWith("\n")) out += "\n";
            if (node.tagName === "LI") out += "• ";
            node.childNodes.forEach(walk);
            if (block) out += node.tagName === "P" ? "\n\n" : "\n";
        }

        walk(doc.body);
        return out
            .split("\n").map((line) => line.replace(/^ +| +$/g, "")).join("\n")
            .replace(/\n{3,}/g, "\n\n")
            .trim();
    }

    function autoGrow(area) {
        area.style.height = "auto";
        const max = Math.max(240, Math.round(window.innerHeight * 0.7));
        area.style.height = Math.min(area.scrollHeight + 2, max) + "px";
        area.style.overflowY = area.scrollHeight + 2 > max ? "auto" : "hidden";
    }

    function setupTextareas() {
        const areas = document.querySelectorAll(".sm-post-form textarea, .sm-calendar-form textarea, [data-sm-grow]");
        areas.forEach((area) => {
            autoGrow(area);
            area.addEventListener("input", () => autoGrow(area));
        });
        // Campo recolhido (<details>): mede de novo ao abrir.
        document.querySelectorAll(".sm-optional-field").forEach((box) => {
            box.addEventListener("toggle", () => {
                const area = box.querySelector("textarea");
                if (area && box.open) autoGrow(area);
            });
        });

        document.addEventListener("paste", (event) => {
            const area = event.target.closest && event.target.closest("textarea");
            if (!area || !event.clipboardData) return;
            const html = event.clipboardData.getData("text/html");
            const plain = event.clipboardData.getData("text/plain");
            if (!html) return;
            const text = htmlToText(html);
            // Só troca quando o HTML traz mais quebras de linha do que o texto puro.
            const breaks = (value) => (value.match(/\n/g) || []).length;
            const keepsLink = /\(https?:\/\//.test(text) && !/https?:\/\//.test(plain);
            if (!text || (breaks(text) <= breaks(plain) && !keepsLink)) return;
            event.preventDefault();
            const start = area.selectionStart;
            const end = area.selectionEnd;
            area.setRangeText(text, start, end, "end");
            area.dispatchEvent(new Event("input", { bubbles: true }));
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        const board = document.querySelector("[data-sm-kanban]");
        if (board && board.dataset.kind === "calendar") setupCalendarKanban(board);
        else if (board) setupKanban(board);
        document.querySelectorAll("[data-sm-kanban]").forEach(setupDragScroll);

        const grid = document.querySelector("[data-sm-calendar]");
        const page = document.querySelector("[data-social-page]");
        if (grid && page && page.dataset.canEdit === "1") setupCalendar(grid);

        document.querySelectorAll("[data-sm-inline]").forEach(setupInlineTable);
        if (page && document.querySelector("[data-sm-list]")) setupColumnResize(page);

        setupChat();
        setupAskLink();
        setupInstagramEmbeds();
        const feed = document.querySelector("[data-sm-feed]");
        if (feed) setupFeed(feed);
        setupCollabPicker();
    setupTransfer();
        setupFormatToggle();
        setupGenerateForm();
        setupSideTabs();
        setupMenus();
        setupUnsavedGuard();
        setupTextareas();
    });
})();

// Transferir peça: o dia acompanha o mês do cronograma escolhido.
function setupTransfer() {
    document.querySelectorAll("[data-transfer-toggle]").forEach((button) => {
        const box = document.getElementById(button.getAttribute("aria-controls"));
        if (!box) return;
        button.addEventListener("click", () => {
            box.hidden = !box.hidden;
            button.setAttribute("aria-expanded", String(!box.hidden));
            if (!box.hidden) box.querySelector("select, input")?.focus();
        });
        const close = () => {
            box.hidden = true;
            button.setAttribute("aria-expanded", "false");
        };
        document.addEventListener("click", (event) => {
            if (!box.hidden && !box.contains(event.target) && !button.contains(event.target)) close();
        });
        box.addEventListener("keydown", (event) => {
            if (event.key === "Escape") { close(); button.focus(); }
        });
    });
    document.querySelectorAll("[data-transfer]").forEach((form) => {
        const select = form.querySelector("select[name=calendar_id]");
        const input = form.querySelector("input[name=date]");
        if (!select || !input) return;
        select.addEventListener("change", () => {
            const option = select.selectedOptions[0];
            input.min = option.dataset.first;
            input.max = option.dataset.last;
            input.value = option.dataset.suggested;
        });
    });
}
