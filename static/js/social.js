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

            if (from === "client" && to !== "adjustments" && to !== "approved") {
                showError("De \"Com o cliente\" a peça só vai para Ajustes ou para Aprovado/Programado.");
                return;
            }

            if (to === "adjustments") {
                const answer = await askDetails({
                    title: "Cliente pediu ajuste",
                    hint: "O que o cliente pediu? Fica registrado no histórico da peça.",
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

    document.addEventListener("DOMContentLoaded", () => {
        const board = document.querySelector("[data-sm-kanban]");
        if (board && board.dataset.kind === "calendar") setupCalendarKanban(board);
        else if (board) setupKanban(board);

        const grid = document.querySelector("[data-sm-calendar]");
        const page = document.querySelector("[data-social-page]");
        if (grid && page && page.dataset.canEdit === "1") setupCalendar(grid);

        setupFormatToggle();
        setupGenerateForm();
        setupSideTabs();
        setupMenus();
    });
})();
