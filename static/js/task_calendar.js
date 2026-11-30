/* ============================================================
   TAREFAS: calendário (mês e semana)
   As tarefas aparecem no dia do prazo, uma abaixo da outra, em
   blocos com horário, título e cliente. As ocorrências futuras das
   tarefas recorrentes que ainda não viraram tarefa aparecem como
   "Previstas" (vêm de /api/tarefas/previstas).

   As tarefas vêm das linhas da lista (.task-item) e passam pelos
   mesmos filtros (page.tasksMatches, de tasks_list.js).
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const page = document.getElementById("tasksPage");
    const root = document.getElementById("taskCalendar");

    if (!page || !root) {
        return;
    }

    const MODE_KEY = "prospecte.tasks.calendarMode";

    /* Quantos blocos cada dia mostra no mês antes do "+N mais". */
    const MONTH_LIMIT = 3;

    const WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];
    const MONTHS = [
        "janeiro", "fevereiro", "março", "abril", "maio", "junho",
        "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"
    ];

    const body = root.querySelector("[data-cal-body]");
    const title = root.querySelector("[data-cal-title]");
    const note = root.querySelector("[data-cal-note]");
    const modeButtons = root.querySelectorAll("[data-cal-mode]");
    const projectedUrl = root.dataset.projectedUrl;

    const state = {
        mode: readMode(),
        anchor: startOfDay(new Date())
    };

    /* Previsões já buscadas, por período. */
    const projectedCache = {};


    /* --------------------------------------------------------
       DATAS (sempre no calendário local, sem fuso: o prazo vem
       como "2026-10-19T18:00:00-03:00" e usamos dia e hora dele)
       -------------------------------------------------------- */

    function startOfDay(date) {
        return new Date(date.getFullYear(), date.getMonth(), date.getDate());
    }

    function addDays(date, days) {
        return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days);
    }

    /* Semana começa na segunda, como o planejamento semanal. */
    function startOfWeek(date) {
        return addDays(date, -((date.getDay() + 6) % 7));
    }

    function key(date) {
        return date.getFullYear() + "-" +
            String(date.getMonth() + 1).padStart(2, "0") + "-" +
            String(date.getDate()).padStart(2, "0");
    }

    function range() {
        if (state.mode === "week") {
            const start = startOfWeek(state.anchor);
            return { start: start, end: addDays(start, 6) };
        }

        const first = new Date(state.anchor.getFullYear(), state.anchor.getMonth(), 1);
        const last = new Date(state.anchor.getFullYear(), state.anchor.getMonth() + 1, 0);
        const start = startOfWeek(first);

        return { start: start, end: addDays(startOfWeek(last), 6) };
    }

    function formatTime(time) {
        const parts = time.split(":");
        return parts[0] + "h" + (parts[1] !== "00" ? parts[1] : "");
    }

    function heading() {
        if (state.mode === "month") {
            return capitalize(MONTHS[state.anchor.getMonth()]) +
                " de " + state.anchor.getFullYear();
        }

        const r = range();
        const sameMonth = r.start.getMonth() === r.end.getMonth();

        return r.start.getDate() +
            (sameMonth ? "" : " de " + MONTHS[r.start.getMonth()].slice(0, 3) + ".") +
            " – " + r.end.getDate() + " de " +
            MONTHS[r.end.getMonth()].slice(0, 3) + ". de " + r.end.getFullYear();
    }

    function capitalize(text) {
        return text.charAt(0).toUpperCase() + text.slice(1);
    }


    /* --------------------------------------------------------
       ITENS: tarefas da lista + previstas
       -------------------------------------------------------- */

    function taskItems() {
        const matches = page.tasksMatches || function () { return true; };
        const items = [];
        let withoutDue = 0;

        document.querySelectorAll(".task-item").forEach(function (row) {
            if (!matches(row)) {
                return;
            }

            const due = row.dataset.dueIso;

            if (!due) {
                withoutDue += 1;
                return;
            }

            items.push({
                date: due.slice(0, 10),
                time: due.slice(11, 16),
                title: row.dataset.title,
                client: row.dataset.clientName,
                assignee: row.dataset.assigneeName,
                status: row.dataset.status,
                overdue: row.dataset.dueAlert === "overdue",
                recurring: row.dataset.recurring === "1",
                approval: row.dataset.approval === "1",
                blocked: Boolean(row.dataset.blocked),
                href: row.dataset.href,
                planned: row.dataset.planned || "",
                delivery: row.dataset.delivery || "",
                projected: false
            });
        });

        return { items: items, withoutDue: withoutDue };
    }

    /* A previsão passa pelos mesmos filtros: ganha os data-* de uma
       tarefa "A fazer" e planejada. */
    function projectedItems(list) {
        const matches = page.tasksMatches || function () { return true; };

        return list
            .filter(function (item) {
                return matches({
                    dataset: {
                        accountId: item.account_id,
                        clientId: item.client_id,
                        status: "pending",
                        priority: item.priority,
                        planning: "planned",
                        assignedTo: item.assigned_to,
                        assignees: " " + (item.assignee_ids || [item.assigned_to]).join(" ") + " ",
                        createdBy: item.created_by || "",
                        search: [
                            item.title, item.task_type_label,
                            item.assigned_to_name, item.client_name
                        ].join(" ").toLowerCase()
                    }
                });
            })
            .map(function (item) {
                return {
                    date: item.date,
                    time: item.time,
                    title: item.title,
                    client: item.client_name,
                    assignee: item.assigned_to_name,
                    status: "pending",
                    overdue: false,
                    recurring: true,
                    approval: item.requires_approval,
                    href: item.url,
                    projected: true,
                    frequency: item.frequency_label
                };
            });
    }

    function loadProjected(r) {
        const cacheKey = key(r.start) + "_" + key(r.end);

        /* Previsões só existem de hoje em diante. */
        if (r.end < startOfDay(new Date()) || !projectedUrl) {
            return Promise.resolve([]);
        }

        if (!projectedCache[cacheKey]) {
            projectedCache[cacheKey] = fetch(
                projectedUrl + "?inicio=" + key(r.start) + "&fim=" + key(r.end),
                { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" }
            )
                .then(function (response) { return response.json(); })
                .then(function (data) {
                    if (!data.ok) {
                        throw new Error(data.error || "");
                    }
                    return data.occurrences;
                })
                .catch(function () {
                    delete projectedCache[cacheKey];
                    return null;
                });
        }

        return projectedCache[cacheKey];
    }


    /* --------------------------------------------------------
       DESENHO
       -------------------------------------------------------- */

    function element(tag, className, text) {
        const node = document.createElement(tag);

        if (className) {
            node.className = className;
        }

        if (text !== undefined) {
            node.textContent = text;
        }

        return node;
    }

    /* Planejada x realizada (services/task_dates.py). */
    const DELIVERY_TEXT = {
        on_time: "Entregue no prazo",
        late: "Entregue com atraso",
        overdue: "Atrasada em relação ao planejado"
    };

    function shortDate(iso) {
        return iso ? iso.slice(8, 10) + "/" + iso.slice(5, 7) : "";
    }

    function block(item, detailed) {
        const link = element("a", "cal-item cal-status-" + item.status);
        const plannedLate = item.delivery === "late" || item.delivery === "overdue";

        link.href = item.href;
        link.classList.toggle("is-overdue", item.overdue);
        link.classList.toggle("is-projected", item.projected);
        link.classList.toggle("is-done", item.status === "completed");
        link.classList.toggle("is-planned-late", plannedLate);

        link.title = [
            formatTime(item.time) + " · " + item.title,
            item.client,
            item.assignee,
            item.planned && item.planned !== item.date
                ? "Planejada para " + shortDate(item.planned)
                : "",
            DELIVERY_TEXT[item.delivery] || "",
            item.projected
                ? "Prevista: " + item.frequency + ". Será criada uma semana antes."
                : ""
        ].filter(Boolean).join("\n");

        const top = element("span", "cal-item-top");

        top.appendChild(element("span", "cal-item-time", formatTime(item.time)));

        if (item.recurring) {
            const icon = element("i", "bi bi-arrow-repeat cal-item-icon");
            icon.setAttribute("aria-label", "Recorrente");
            top.appendChild(icon);
        }

        if (item.approval) {
            const icon = element("i", "bi bi-patch-check cal-item-icon");
            icon.setAttribute("aria-label", "Precisa de aprovação");
            top.appendChild(icon);
        }

        if (item.blocked) {
            const flag = element("span", "cal-item-blocked", "🚧");
            flag.setAttribute("aria-label", "Impedida");
            flag.title = "Tarefa com impedimento";
            top.appendChild(flag);
        }

        if (item.projected) {
            top.appendChild(element("span", "cal-item-flag", "Prevista"));
        }

        /* Prazo remarcado: a data planejada fica à vista. */
        if (item.planned && item.planned !== item.date) {
            const flag = element("span", "cal-item-planned", "plan. " + shortDate(item.planned));
            flag.title = "Data planejada";
            top.appendChild(flag);
        }

        link.appendChild(top);
        link.appendChild(element("span", "cal-item-title", item.title));
        link.appendChild(element(
            "span",
            "cal-item-meta",
            detailed ? item.client + " · " + item.assignee : item.client
        ));

        return link;
    }

    function byDay(items) {
        const days = {};

        items.forEach(function (item) {
            (days[item.date] = days[item.date] || []).push(item);
        });

        Object.keys(days).forEach(function (day) {
            days[day].sort(function (a, b) {
                return a.time.localeCompare(b.time) ||
                    a.title.localeCompare(b.title, "pt-BR");
            });
        });

        return days;
    }

    function dayHeader(date, todayKey, inMonth) {
        const head = element("div", "cal-day-head");
        const number = element("span", "cal-day-number", String(date.getDate()));

        if (key(date) === todayKey) {
            number.classList.add("is-today");
            number.setAttribute("aria-label", "Hoje, " + date.getDate());
        }

        head.appendChild(element("span", "cal-day-weekday", WEEKDAYS[(date.getDay() + 6) % 7]));
        head.appendChild(number);

        if (inMonth === false) {
            head.classList.add("is-muted");
        }

        return head;
    }

    function renderMonth(r, days) {
        const grid = element("div", "cal-grid cal-month");
        const todayKey = key(new Date());
        const month = state.anchor.getMonth();

        WEEKDAYS.forEach(function (name) {
            grid.appendChild(element("div", "cal-weekday", name));
        });

        for (let day = r.start; day <= r.end; day = addDays(day, 1)) {
            const items = days[key(day)] || [];
            const cell = element("div", "cal-day");
            const inMonth = day.getMonth() === month;

            cell.classList.toggle("is-other-month", !inMonth);
            cell.classList.toggle("is-today", key(day) === todayKey);
            cell.appendChild(dayHeader(day, todayKey, inMonth));

            const list = element("div", "cal-day-items");

            items.slice(0, MONTH_LIMIT).forEach(function (item) {
                list.appendChild(block(item, false));
            });

            cell.appendChild(list);

            /* "+N mais" e, no celular, o número de tarefas do dia: abrem
               a semana daquele dia, onde aparecem todas. */
            const extra = items.length - MONTH_LIMIT;
            const dayDate = day;

            if (extra > 0) {
                const more = element("button", "cal-more", "+" + extra + " mais");
                more.type = "button";
                more.addEventListener("click", function () { openWeek(dayDate); });
                cell.appendChild(more);
            }

            if (items.length) {
                const count = element("button", "cal-day-count", String(items.length));
                count.type = "button";
                count.setAttribute(
                    "aria-label",
                    items.length + (items.length === 1 ? " tarefa" : " tarefas") +
                    " em " + dayDate.getDate() + "/" + (dayDate.getMonth() + 1)
                );
                count.addEventListener("click", function () { openWeek(dayDate); });
                cell.appendChild(count);
            }

            grid.appendChild(cell);
        }

        return grid;
    }

    function renderWeek(r, days) {
        const grid = element("div", "cal-grid cal-week");
        const todayKey = key(new Date());

        for (let day = r.start; day <= r.end; day = addDays(day, 1)) {
            const items = days[key(day)] || [];
            const column = element("div", "cal-day");

            column.classList.toggle("is-today", key(day) === todayKey);
            column.appendChild(dayHeader(day, todayKey));

            const list = element("div", "cal-day-items");

            items.forEach(function (item) {
                list.appendChild(block(item, true));
            });

            if (!items.length) {
                list.appendChild(element("span", "cal-day-empty", "Sem tarefas"));
            }

            column.appendChild(list);
            grid.appendChild(column);
        }

        return grid;
    }

    let renderId = 0;

    function render() {
        if (root.hidden) {
            return;
        }

        const r = range();
        const current = ++renderId;
        const tasks = taskItems();

        title.textContent = heading();

        modeButtons.forEach(function (button) {
            button.setAttribute(
                "aria-pressed", button.dataset.calMode === state.mode ? "true" : "false"
            );
        });

        /* Desenha já com as tarefas; as previstas entram quando chegarem. */
        paint(r, tasks, []);

        loadProjected(r).then(function (projected) {
            if (current !== renderId) {
                return;
            }

            paint(r, tasks, projected || [], projected === null);
        });
    }

    function paint(r, tasks, projected, projectedFailed) {
        const items = tasks.items.concat(projectedItems(projected));
        const days = byDay(items);

        body.replaceChildren(
            state.mode === "week" ? renderWeek(r, days) : renderMonth(r, days)
        );

        const notes = [];

        if (tasks.withoutDue) {
            notes.push(
                tasks.withoutDue +
                (tasks.withoutDue === 1 ? " tarefa sem prazo não aparece" : " tarefas sem prazo não aparecem")
            );
        }

        if (projectedFailed) {
            notes.push("não foi possível carregar as previstas");
        }

        note.hidden = !notes.length;
        note.textContent = notes.length ? capitalize(notes.join(" · ")) + "." : "";
    }


    /* --------------------------------------------------------
       NAVEGAÇÃO
       -------------------------------------------------------- */

    function readMode() {
        try {
            return localStorage.getItem(MODE_KEY) === "week" ? "week" : "month";
        } catch (error) {
            return "month";
        }
    }

    function setMode(mode) {
        state.mode = mode;

        try {
            localStorage.setItem(MODE_KEY, mode);
        } catch (error) {
            /* Sem armazenamento (aba anônima): só não lembra. */
        }

        render();
    }

    function openWeek(date) {
        state.anchor = date;
        setMode("week");
    }

    function move(step) {
        if (state.mode === "week") {
            state.anchor = addDays(state.anchor, step * 7);
        } else {
            state.anchor = new Date(
                state.anchor.getFullYear(), state.anchor.getMonth() + step, 1
            );
        }

        render();
    }

    root.querySelector("[data-cal-prev]").addEventListener("click", function () { move(-1); });
    root.querySelector("[data-cal-next]").addEventListener("click", function () { move(1); });
    root.querySelector("[data-cal-today]").addEventListener("click", function () {
        state.anchor = startOfDay(new Date());
        render();
    });

    modeButtons.forEach(function (button) {
        button.addEventListener("click", function () {
            setMode(button.dataset.calMode);
        });
    });

    page.addEventListener("tasks:filtered", render);
    page.addEventListener("tasks:view", render);

    render();

});
