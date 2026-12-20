/* ============================================================
   TAREFAS: lista agrupada por cliente, Kanban por status e
   calendário pelo prazo.
   Filtros, busca, indicadores, recolher/expandir, troca de
   visualização e mudança de status sem recarregar a página.

   A lista e o Kanban mostram as mesmas tarefas: cada tarefa tem
   uma linha (.task-item) e um cartão (.kanban-card) com os mesmos
   data-*. A linha é a referência para os indicadores. O calendário
   (task_calendar.js) é montado a partir das linhas e recebe os
   filtros pelo evento "tasks:filtered".
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    /* Quantas tarefas cada cliente mostra antes do "Ver todas". */
    const GROUP_LIMIT = 5;
    const WORKDAY_HOURS = 8;
    const OPEN_STATUSES = ["pending", "in_progress", "waiting_client", "in_review", "awaiting_approval"];

    function formatHours(value) {
        const total = Math.round(value * 60);
        const h = Math.floor(total / 60);
        const m = total % 60;
        if (!h) return m + "min";
        return m ? h + "h" + String(m).padStart(2, "0") : h + "h";
    }

    const COLLAPSED_KEY = "prospecte.tasks.collapsed";
    const VIEW_KEY = "prospecte.tasks.view";

    const page = document.getElementById("tasksPage");

    /* Endereços das ações: um modelo na página com um id de mentira,
       trocado pelo id da tarefa (em vez de 4 endereços em cada tarefa). */
    const ZERO_ID = "00000000-0000-0000-0000-000000000000";

    function taskUrl(kind, taskId) {
        return (page.dataset["url" + kind] || "").replace(ZERO_ID, taskId);
    }
    const isArchivedView = page.dataset.archived === "true";
    const statusLabels = window.TASK_STATUS_LABELS || {};

    const FILTERS_OPEN_KEY = "prospecte.tasks.filtersOpen";

    const managerFilter = document.getElementById("taskManagerFilter");
    const clientFilter = document.getElementById("taskClientFilter");
    const statusFilter = document.getElementById("taskStatusFilter");
    const priorityFilter = document.getElementById("taskPriorityFilter");
    const planningFilter = document.getElementById("taskPlanningFilter");
    const blockedFilter = document.getElementById("taskBlockedFilter");
    const creatorFilter = document.getElementById("taskCreatorFilter");
    const boardFilter = document.getElementById("taskBoardFilter");
    const deliveryFilter = document.getElementById("taskDeliveryFilter");
    const searchInput = document.getElementById("taskSearch");

    /* Filtros do painel "Filtros" (contam no número do botão). */
    const panelSelects = [
        clientFilter, statusFilter, priorityFilter, planningFilter, managerFilter,
        blockedFilter, creatorFilter, deliveryFilter
    ];

    const peopleFilter = document.getElementById("taskPeopleFilter");
    const peopleBoxes = Array.prototype.slice.call(
        peopleFilter.querySelectorAll('input[type="checkbox"]')
    );
    const peopleSummary = document.getElementById("taskPeopleSummary");
    const mineButton = document.getElementById("taskMine");
    const currentUser = page.dataset.currentUser || (
        document.getElementById("newTaskModal")
            ? document.getElementById("newTaskModal").dataset.currentUser
            : ""
    );

    const periodPresets = document.querySelectorAll("[data-period]");
    const periodSince = document.getElementById("taskPeriodSince");
    const periodUntil = document.getElementById("taskPeriodUntil");

    const filtersToggle = document.getElementById("taskFiltersToggle");
    const filtersPanel = document.getElementById("taskFiltersPanel");
    const filterCount = document.getElementById("taskFilterCount");

    const groups = Array.prototype.slice.call(
        document.querySelectorAll(".task-group")
    );
    const listView = document.getElementById("taskGroups");
    const board = document.getElementById("taskBoard");
    const calendar = document.getElementById("taskCalendar");
    const columns = Array.prototype.slice.call(
        document.querySelectorAll(".kanban-column")
    );
    const noResults = document.getElementById("tasksNoResults");
    const actionError = document.getElementById("tasksActionError");

    const kpis = {
        total: document.getElementById("kpiTotal"),
        pending: document.getElementById("kpiPending"),
        in_progress: document.getElementById("kpiInProgress"),
        completed: document.getElementById("kpiCompleted"),
        unplanned: document.getElementById("kpiUnplanned")
    };


    /* --------------------------------------------------------
       FILTROS, BUSCA E INDICADORES
       -------------------------------------------------------- */

    /* Busca sem diferenciar acentos nem maiúsculas. */
    function normalize(text) {
        return (text || "")
            .toLowerCase()
            .normalize("NFD")
            .replace(/[̀-ͯ]/g, "");
    }

    function value(field) {
        return field ? field.value : "";
    }

    /* Datas como "AAAA-MM-DD", no calendário local (Brasília). */
    function dateKey(date) {
        return date.getFullYear() + "-" +
            String(date.getMonth() + 1).padStart(2, "0") + "-" +
            String(date.getDate()).padStart(2, "0");
    }

    function shiftDays(date, days) {
        return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days);
    }

    function selectedPeople() {
        return peopleBoxes
            .filter(function (box) { return box.checked; })
            .map(function (box) { return box.value; });
    }

    function hasPerson(data, personId) {
        return (data.assignees || " " + data.assignedTo + " ")
            .indexOf(" " + personId + " ") !== -1;
    }

    /* A tarefa aguardando aprovação também é de quem aprova: aparece
       em "Minhas tarefas" e no filtro de Responsáveis dessa pessoa. */
    function isApproverOf(data, personId) {
        return data.status === "awaiting_approval" && data.approver === personId;
    }


    /* PERÍODO (pelo prazo)
       "overdue" = só as atrasadas abertas. Nos demais, vale o prazo
       entre as datas; se o período inclui hoje, entram também as
       atrasadas que continuam abertas, que também são para fazer. */

    let periodMode = "all";

    function presetRange(mode) {
        const today = new Date();

        if (mode === "overdue") {
            return { since: "", until: dateKey(shiftDays(today, -1)) };
        }

        if (mode === "today") {
            return { since: dateKey(today), until: dateKey(today) };
        }

        if (mode === "week") {
            /* Segunda a domingo, como o planejamento semanal. */
            const monday = shiftDays(today, -((today.getDay() + 6) % 7));
            return { since: dateKey(monday), until: dateKey(shiftDays(monday, 6)) };
        }

        if (mode === "month") {
            return {
                since: dateKey(new Date(today.getFullYear(), today.getMonth(), 1)),
                until: dateKey(new Date(today.getFullYear(), today.getMonth() + 1, 0))
            };
        }

        return { since: "", until: "" };
    }

    function setPeriod(mode, skipApply) {
        const range = presetRange(mode);

        periodMode = mode;
        periodSince.value = range.since;
        periodUntil.value = range.until;

        periodPresets.forEach(function (button) {
            button.classList.toggle("is-active", button.dataset.period === mode);
        });

        if (!skipApply) {
            applyFilters();
        }
    }

    function currentPeriod() {
        const today = dateKey(new Date());

        if (periodMode === "overdue") {
            return { overdueOnly: true, today: today };
        }

        let since = periodSince.value;
        const until = periodUntil.value;

        if (!since && !until) {
            return null;
        }

        /* Só "até" uma data futura: de hoje até ela, com as atrasadas. */
        if (!since && until >= today) {
            since = today;
        }

        return { since: since, until: until, today: today };
    }

    function inPeriod(data, period) {
        const due = (data.dueIso || "").slice(0, 10);
        const overdueOpen = data.dueAlert === "overdue";

        if (period.overdueOnly) {
            return overdueOpen;
        }

        if (!due) {
            return false;
        }

        if (period.until && due > period.until) {
            return false;
        }

        if (period.since && due < period.since) {
            const includesToday =
                period.since <= period.today &&
                (!period.until || period.until >= period.today);

            return includesToday && overdueOpen;
        }

        return true;
    }


    /* "Em breve": a pessoa tem uma etapa futura, mas ainda não é a vez
       dela (services/task_dates.py). */
    function isUpcomingFor(data, personId) {
        return (data.upcoming || "").indexOf(" " + personId + " ") !== -1;
    }

    /* true, false ou "upcoming": em "Minhas tarefas", as tarefas em que
       a minha etapa ainda vai chegar também aparecem, mas não contam
       nos indicadores. */
    function matches(row, filters) {
        const data = row.dataset;
        let result = true;

        /* Responsáveis: só as tarefas que alguma das pessoas escolhidas
           executa, em qualquer cliente. */
        if (filters.people.length && !filters.people.some(function (personId) {
            return hasPerson(data, personId) || isApproverOf(data, personId);
        })) {
            if (!filters.mine || !isUpcomingFor(data, currentUser)) {
                return false;
            }
            result = "upcoming";
        }

        /* Entrega: data planejada x realizada. */
        if (filters.delivery === "rescheduled") {
            if (!data.rescheduled) {
                return false;
            }
        } else if (filters.delivery && data.delivery !== filters.delivery) {
            return false;
        }

        /* Conta de: o responsável pela conta naquela tarefa (o gestor no
           tráfego, o responsável no social), seja quem for que executa. */
        if (filters.manager && data.accountId !== filters.manager) {
            return false;
        }

        if (filters.client && data.clientId !== filters.client) {
            return false;
        }

        if (filters.status === "not_completed") {
            /* "Não realizada" (ticket #13) também já está encerrada. */
            if (data.status === "completed" || data.status === "not_done") {
                return false;
            }
        } else if (filters.status && data.status !== filters.status) {
            return false;
        }

        if (filters.priority && data.priority !== filters.priority) {
            return false;
        }

        if (filters.planning && data.planning !== filters.planning) {
            return false;
        }

        if (filters.blocked === "blocked" && !data.blocked) {
            return false;
        }

        if (filters.blocked === "clear" && data.blocked) {
            return false;
        }

        if (filters.board && data.boardId && data.boardId !== filters.board) {
            return false;
        }

        /* Criada por: outra pessoa ou eu. Junto com "Minhas tarefas",
           "outros" mostra exatamente as que alguém adicionou para mim. */
        if (filters.creator === "others" &&
                (!data.createdBy || data.createdBy === currentUser)) {
            return false;
        }

        if (filters.creator === "mine" && data.createdBy !== currentUser) {
            return false;
        }

        if (filters.period && !inPeriod(data, filters.period)) {
            return false;
        }

        if (filters.search) {
            if (!row.searchText) {
                row.searchText = normalize(
                    data.search + " " + (data.searchSubtasks || "")
                );
            }

            if (row.searchText.indexOf(filters.search) === -1) {
                return false;
            }
        }

        return result;
    }

    function syncFilterControls(filters) {
        const people = filters.people;

        peopleSummary.textContent = !people.length
            ? "Todos"
            : people.length > 2
                ? people.length + " pessoas"
                : peopleBoxes
                    .filter(function (box) { return box.checked; })
                    .map(function (box) { return box.dataset.name; })
                    .join(", ");

        if (mineButton) {
            mineButton.setAttribute(
                "aria-pressed",
                people.length === 1 && people[0] === currentUser ? "true" : "false"
            );
        }

        const active = panelSelects.filter(function (select) {
            return select && select.value;
        }).length + (people.length ? 1 : 0);

        filterCount.hidden = active === 0;
        filterCount.textContent = active;
    }

    function applyFilters() {

        const people = selectedPeople();
        const filters = {
            people: people,
            mine: people.length === 1 && people[0] === currentUser,
            delivery: value(deliveryFilter),
            manager: value(managerFilter),
            client: value(clientFilter),
            status: value(statusFilter),
            priority: value(priorityFilter),
            planning: value(planningFilter),
            blocked: value(blockedFilter),
            creator: value(creatorFilter),
            board: value(boardFilter),
            period: currentPeriod(),
            search: normalize(value(searchInput)).trim()
        };

        syncFilterControls(filters);

        const counts = {
            total: 0, pending: 0, in_progress: 0, completed: 0, unplanned: 0
        };
        let totalRows = 0;

        groups.forEach(function (group) {

            const rows = group.querySelectorAll(".task-item");
            const showAll = group.querySelector("[data-show-all]");

            /* Com um cliente escolhido ou uma busca, nada fica escondido. */
            /* Lista pelo prazo: sem limite por grupo (o prazo é o guia). */
            const expanded =
                group.hasAttribute("data-no-limit") ||
                group.classList.contains("is-expanded") ||
                Boolean(filters.client) ||
                Boolean(filters.search);

            let matched = 0;
            let overdue = 0;
            let hours = 0;

            rows.forEach(function (row) {

                totalRows += 1;

                const result = matches(row, filters);

                row.classList.toggle("is-upcoming", result === "upcoming");

                if (!result) {
                    row.hidden = true;
                    return;
                }

                matched += 1;
                row.hidden = !expanded && matched > GROUP_LIMIT;

                /* "Em breve" aparece, mas não soma: ainda não é a sua vez. */
                if (result === "upcoming") {
                    return;
                }

                counts.total += 1;

                if (row.dataset.status in counts) {
                    counts[row.dataset.status] += 1;
                }

                if (row.dataset.planning === "unplanned") {
                    counts.unplanned += 1;
                }

                if (row.dataset.dueAlert === "overdue") {
                    overdue += 1;
                }

                if (OPEN_STATUSES.indexOf(row.dataset.status) !== -1) {
                    hours += parseFloat(row.dataset.estimate) || 0;
                }

            });

            group.hidden = matched === 0;

            /* Soma do tempo estimado das tarefas abertas que aparecem.
               Em "Hoje", passar de 8h (a jornada) fica em destaque. */
            const hoursTag = group.querySelector("[data-group-hours]");
            if (hoursTag) {
                hoursTag.hidden = hours <= 0;
                hoursTag.textContent = formatHours(hours) + " estimadas";
                const isToday = group.dataset.clientId === "prazo-today";
                hoursTag.classList.toggle("is-over", isToday && hours > WORKDAY_HOURS);
                hoursTag.title = isToday && hours > WORKDAY_HOURS
                    ? "Passa das " + WORKDAY_HOURS + "h do dia. Filtre por responsável para ver por pessoa."
                    : "Soma do tempo estimado das tarefas abertas deste grupo";
            }

            group.querySelector("[data-group-count]").textContent =
                matched + (matched === 1 ? " tarefa" : " tarefas");

            const overdueTag = group.querySelector("[data-group-overdue]");

            overdueTag.hidden = overdue === 0;
            overdueTag.textContent =
                overdue + (overdue === 1 ? " atrasada" : " atrasadas");

            /* "Ver todas" só aparece quando há tarefas escondidas
               (ou para voltar a mostrar menos). */
            const canToggle =
                matched > GROUP_LIMIT && !filters.client && !filters.search &&
                !group.hasAttribute("data-no-limit");

            showAll.hidden = !canToggle;
            showAll.setAttribute("aria-expanded", expanded ? "true" : "false");
            showAll.querySelector("span").textContent = expanded
                ? "Ver menos"
                : "Ver todas";

        });

        kpis.total.textContent = counts.total;
        kpis.pending.textContent = counts.pending;
        kpis.in_progress.textContent = counts.in_progress;
        kpis.completed.textContent = counts.completed;
        kpis.unplanned.textContent = counts.unplanned;

        /* Kanban: mesmos filtros, sem o limite por cliente. */
        columns.forEach(function (column) {

            let visible = 0;

            column.querySelectorAll(".kanban-card").forEach(function (card) {
                const result = matches(card, filters);

                card.hidden = !result;
                card.classList.toggle("is-upcoming", result === "upcoming");

                if (!card.hidden) {
                    visible += 1;
                }
            });

            column.querySelector("[data-column-count]").textContent = visible;
            column.querySelector("[data-column-empty]").hidden = visible > 0;

        });

        /* "Nenhuma tarefa encontrada" é só para filtro/busca sem
           resultado; lista vazia de verdade tem o seu próprio aviso. */
        noResults.hidden = totalRows === 0 || counts.total > 0;

        /* O calendário redesenha com os mesmos filtros, menos o período
           (ele já é por data). Fica guardado na página para ele ler. */
        const calendarFilters = Object.assign({}, filters, { period: null });

        page.tasksMatches = function (item) {
            return matches(item, calendarFilters);
        };
        page.dispatchEvent(new CustomEvent("tasks:filtered"));

        syncKanbanBoard();
        writeUrlState();

    }


    /* Responsáveis e "Conta de" restringem a lista de clientes: ficam
       os clientes em que alguma das pessoas executa tarefa e, com
       "Conta de", os clientes daquela pessoa (data-people).
       As opções são recriadas (e não escondidas) porque o Safari
       ignora "hidden" em <option>. */

    const allClientOptions = Array.prototype.slice.call(
        clientFilter.options, 1
    );

    /* "id do cliente|id de quem executa" de cada tarefa da tela. */
    const executes = {};

    document.querySelectorAll(".task-item").forEach(function (row) {
        (row.dataset.assignees || row.dataset.assignedTo).trim().split(/\s+/)
            .forEach(function (personId) {
                executes[row.dataset.clientId + "|" + personId] = true;
            });

        if (row.dataset.status === "awaiting_approval" && row.dataset.approver) {
            executes[row.dataset.clientId + "|" + row.dataset.approver] = true;
        }
    });

    function syncClientOptions() {

        const people = selectedPeople();
        const manager = value(managerFilter);
        const selected = clientFilter.value;

        allClientOptions.forEach(function (option) {
            option.remove();
        });

        allClientOptions.forEach(function (option) {
            const byPeople = !people.length || people.some(function (personId) {
                return executes[option.value + "|" + personId];
            });
            const byAccount = !manager ||
                (option.dataset.people || "").indexOf(" " + manager + " ") !== -1;

            if (byPeople && byAccount) {
                clientFilter.appendChild(option);
            }
        });

        /* Se o cliente escolhido saiu da lista, volta para "Todos". */
        const stillAvailable = Array.prototype.some.call(
            clientFilter.options,
            function (option) {
                return option.value === selected;
            }
        );

        clientFilter.value = stillAvailable ? selected : "";

        clientFilter.options[0].textContent = people.length || manager
            ? "Todos os clientes dessas pessoas"
            : "Todos os clientes";

    }

    [clientFilter, statusFilter, priorityFilter, planningFilter, blockedFilter, creatorFilter, boardFilter, deliveryFilter].forEach(function (select) {
        if (select) {
            select.addEventListener("change", applyFilters);
        }
    });

    /* Kanban: um board por vez. Sem board escolhido, o padrão. */
    function syncKanbanBoard() {
        const sets = Array.prototype.slice.call(
            document.querySelectorAll("[data-board-kanban]")
        );

        if (!sets.length) {
            return;
        }

        let wanted = value(boardFilter);

        if (!wanted && boardFilter) {
            const fallback = boardFilter.querySelector("option[data-default]") ||
                boardFilter.options[1];
            wanted = fallback ? fallback.value : "";
        }

        const shown = sets.find(function (set) {
            return set.dataset.boardKanban === wanted;
        }) || sets[0];

        sets.forEach(function (set) {
            set.hidden = set !== shown;
        });

        board.dataset.shownBoard = shown.dataset.boardKanban;
        syncViewButtons();
    }

    /* Ticket #9: cada board tem a sua aba de Kanban; a aba marcada é a
       do board que está aparecendo. */
    function syncViewButtons() {
        document.querySelectorAll("[data-view]").forEach(function (button) {
            let pressed = button.dataset.view === page.dataset.view;

            if (pressed && button.dataset.viewBoard) {
                pressed = button.dataset.viewBoard === board.dataset.shownBoard;
            }

            button.setAttribute("aria-pressed", pressed ? "true" : "false");
        });
    }

    managerFilter.addEventListener("change", function () {
        syncClientOptions();
        applyFilters();
    });

    peopleFilter.addEventListener("change", function () {
        syncClientOptions();
        applyFilters();
    });

    if (mineButton) {
        mineButton.addEventListener("click", function () {
            const onlyMe = mineButton.getAttribute("aria-pressed") === "true";

            peopleBoxes.forEach(function (box) {
                box.checked = !onlyMe && box.value === currentUser;
            });

            /* Ticket #5: ao ligar o atalho, as concluídas saem da lista.
               Quem quiser vê-las muda o Status depois. */
            if (!onlyMe && statusFilter) {
                statusFilter.value = "not_completed";
            }

            syncClientOptions();
            applyFilters();
        });
    }

    searchInput.addEventListener("input", applyFilters);

    periodPresets.forEach(function (button) {
        button.addEventListener("click", function () {
            setPeriod(button.dataset.period);
        });
    });

    /* Datas digitadas: período personalizado. */
    function syncCustomPeriod() {
        periodMode = periodSince.value || periodUntil.value ? "custom" : "all";

        periodPresets.forEach(function (button) {
            button.classList.toggle(
                "is-active",
                button.dataset.period === (periodMode === "all" ? "all" : "")
            );
        });
    }

    [periodSince, periodUntil].forEach(function (input) {
        input.addEventListener("change", function () {
            syncCustomPeriod();
            applyFilters();
        });
    });


    /* --------------------------------------------------------
       ESTADO NA URL
       Filtros, período, busca e visualização ficam na query string
       (history.replaceState, sem recarregar). Assim sobrevivem ao
       recarregar e aos redirects depois das ações, e o link pode ser
       compartilhado. Cada formulário enviado leva o endereço atual em
       "next", e o servidor volta para ele (routes/tasks.py,
       _back_to_list). ?gestor= é o nome antigo de ?conta=.
       -------------------------------------------------------- */

    const URL_SELECTS = {
        cliente: clientFilter,
        status: statusFilter,
        prioridade: priorityFilter,
        planejamento: planningFilter,
        impedimento: blockedFilter,
        criacao: creatorFilter,
        entrega: deliveryFilter,
        board: boardFilter,
        conta: managerFilter
    };
    const URL_PERIODS = {
        atrasadas: "overdue", hoje: "today", semana: "week", mes: "month"
    };
    const URL_VIEWS = { list: "lista", kanban: "kanban", calendar: "calendario" };

    /* Estado da lista e avisos de uma vez só (estes saem da URL). */
    const URL_KEYS = [
        "cliente", "status", "prioridade", "planejamento", "impedimento",
        "criacao", "entrega", "board", "conta", "gestor", "pessoas", "periodo", "de", "ate", "busca", "visao",
        "message", "log_task", "nova"
    ];

    let urlStateReady = false;

    function setSelect(select, wanted) {
        if (!select || !wanted) {
            return;
        }

        const exists = Array.prototype.some.call(select.options, function (option) {
            return option.value === wanted;
        });

        if (exists) {
            select.value = wanted;
        }
    }

    /* Entrar em Tarefas sem filtro nenhum: já abre em "Minhas tarefas"
       (só as não concluídas), para cada um focar no que é seu.
       Desligar o atalho grava pessoas=todas na URL. */
    const FILTER_PARAMS = URL_KEYS.filter(function (key) {
        return ["visao", "message", "log_task", "nova"].indexOf(key) === -1;
    });
    const MINE_BY_DEFAULT = Boolean(mineButton && mineButton.hasAttribute("data-default-on"));

    function readUrlState() {
        const params = new URLSearchParams(window.location.search);
        const people = (params.get("pessoas") || "").split(",").filter(Boolean);
        const noFilters = !FILTER_PARAMS.some(function (key) { return params.has(key); });

        if (MINE_BY_DEFAULT && noFilters) {
            people.push(currentUser);
            if (statusFilter) {
                params.set("status", "not_completed");
            }
        }

        peopleBoxes.forEach(function (box) {
            box.checked = people.indexOf(box.value) !== -1;
        });

        setSelect(managerFilter, params.get("conta") || params.get("gestor"));

        /* As opções de Cliente dependem de Responsáveis e "Conta de". */
        syncClientOptions();

        Object.keys(URL_SELECTS).forEach(function (key) {
            if (key !== "conta") {
                setSelect(URL_SELECTS[key], params.get(key));
            }
        });

        searchInput.value = params.get("busca") || "";

        const period = params.get("periodo");

        if (URL_PERIODS[period]) {
            /* Relativo a hoje: "Esta semana" continua sendo a semana atual. */
            setPeriod(URL_PERIODS[period], true);
        } else if (params.get("de") || params.get("ate")) {
            periodSince.value = params.get("de") || "";
            periodUntil.value = params.get("ate") || "";
            syncCustomPeriod();
        }
    }

    function currentUrlState() {
        const params = new URLSearchParams(window.location.search);

        URL_KEYS.forEach(function (key) {
            params.delete(key);
        });

        const people = selectedPeople();

        if (people.length) {
            params.set("pessoas", people.join(","));
        } else if (MINE_BY_DEFAULT) {
            params.set("pessoas", "todas");
        }

        Object.keys(URL_SELECTS).forEach(function (key) {
            if (value(URL_SELECTS[key])) {
                params.set(key, value(URL_SELECTS[key]));
            }
        });

        const search = value(searchInput).trim();

        if (search) {
            params.set("busca", search);
        }

        const presetKey = Object.keys(URL_PERIODS).filter(function (key) {
            return URL_PERIODS[key] === periodMode;
        })[0];

        if (presetKey) {
            params.set("periodo", presetKey);
        } else if (periodMode === "custom") {
            if (periodSince.value) {
                params.set("de", periodSince.value);
            }
            if (periodUntil.value) {
                params.set("ate", periodUntil.value);
            }
        }

        if (page.dataset.view && page.dataset.view !== "list") {
            params.set("visao", URL_VIEWS[page.dataset.view]);
        }

        return params;
    }

    function writeUrlState() {
        if (!urlStateReady) {
            return;
        }

        const query = currentUrlState().toString();
        const target = window.location.pathname + (query ? "?" + query : "") +
            window.location.hash;

        if (target !== window.location.pathname + window.location.search +
                window.location.hash) {
            try {
                window.history.replaceState(window.history.state, "", target);
            } catch (error) {
                /* Sem history: só não guarda na URL. */
            }
        }
    }

    /* Endereço atual (já com o estado), para o servidor voltar para ele. */
    function returnUrl() {
        return window.location.pathname + window.location.search;
    }

    /* Todo formulário enviado da lista leva o endereço atual em "next".
       O "submit" chega aqui antes de os dados serem montados, também
       nos formulários criados depois (menu de ações). */
    document.addEventListener("submit", function (event) {
        const form = event.target;

        if (!form || (form.method || "").toLowerCase() !== "post") {
            return;
        }

        let input = form.querySelector('input[name="next"]');

        if (!input) {
            input = document.createElement("input");
            input.type = "hidden";
            input.name = "next";
            form.appendChild(input);
        }

        input.value = returnUrl();
    }, true);

    /* Abrir uma tarefa (ou recorrência) leva o endereço atual, para o
       "Voltar" e o "Salvar" voltarem para a lista como estava. */
    const EDIT_PATH = /\/tarefas\/(recorrentes\/)?[0-9a-f-]{36}\/editar$/i;

    function withReturn(href) {
        const url = new URL(href, window.location.href);

        if (url.origin !== window.location.origin || !EDIT_PATH.test(url.pathname)) {
            return href;
        }

        url.searchParams.set("next", returnUrl());
        return url.pathname + url.search + url.hash;
    }

    function addReturnToLink(event) {
        const link = event.target.closest && event.target.closest("a[href]");

        if (link) {
            link.setAttribute("href", withReturn(link.getAttribute("href")));
        }
    }

    ["click", "auxclick", "contextmenu"].forEach(function (type) {
        document.addEventListener(type, addReturnToLink, true);
    });


    /* Painel "Filtros": aberto por padrão para todo mundo; quem fechar
       continua com ele fechado neste navegador. Com algum filtro já
       escolhido ao abrir a página, ele abre. */

    function setFiltersOpen(open, remember) {
        filtersPanel.hidden = !open;
        filtersToggle.setAttribute("aria-expanded", open ? "true" : "false");
        filtersToggle.classList.toggle("is-active", open);

        if (remember) {
            try {
                localStorage.setItem(FILTERS_OPEN_KEY, open ? "1" : "0");
            } catch (error) {
                /* Sem armazenamento (aba anônima): só não lembra. */
            }
        }
    }

    filtersToggle.addEventListener("click", function () {
        setFiltersOpen(filtersPanel.hidden, true);
    });

    let rememberedOpen = true;

    try {
        rememberedOpen = localStorage.getItem(FILTERS_OPEN_KEY) !== "0";
    } catch (error) {
        rememberedOpen = true;
    }

    setFiltersOpen(rememberedOpen || Boolean(value(managerFilter)), false);


    function clearFilters() {
        panelSelects.forEach(function (select) {
            if (select) {
                select.value = "";
            }
        });

        peopleBoxes.forEach(function (box) {
            box.checked = false;
        });

        searchInput.value = "";

        syncClientOptions();
        setPeriod("all");
    }

    document.getElementById("taskFiltersClear").addEventListener("click", clearFilters);
    document.getElementById("clearFilters").addEventListener("click", clearFilters);


    /* --------------------------------------------------------
       GRUPOS: recolher/expandir e "Ver todas"
       -------------------------------------------------------- */

    /* Os grupos recolhidos são lembrados neste navegador. */

    function readCollapsed() {
        try {
            return JSON.parse(localStorage.getItem(COLLAPSED_KEY)) || [];
        } catch (error) {
            return [];
        }
    }

    function saveCollapsed() {
        const ids = groups
            .filter(function (group) {
                return group.classList.contains("is-collapsed");
            })
            .map(function (group) {
                return group.dataset.clientId;
            });

        try {
            localStorage.setItem(COLLAPSED_KEY, JSON.stringify(ids));
        } catch (error) {
            /* Sem armazenamento (aba anônima): só não lembra. */
        }
    }

    function setCollapsed(group, collapsed) {
        group.classList.toggle("is-collapsed", collapsed);

        group
            .querySelector(".task-group-toggle")
            .setAttribute("aria-expanded", collapsed ? "false" : "true");
    }

    const collapsedIds = readCollapsed();

    groups.forEach(function (group) {

        if (collapsedIds.indexOf(group.dataset.clientId) !== -1) {
            setCollapsed(group, true);
        }

        group
            .querySelector(".task-group-toggle")
            .addEventListener("click", function () {
                setCollapsed(
                    group, !group.classList.contains("is-collapsed")
                );
                saveCollapsed();
            });

        group
            .querySelector("[data-show-all]")
            .addEventListener("click", function () {
                group.classList.toggle("is-expanded");

                /* Ver todas também abre um grupo recolhido. */
                if (group.classList.contains("is-expanded")) {
                    setCollapsed(group, false);
                    saveCollapsed();
                }

                applyFilters();
            });

    });


    /* --------------------------------------------------------
       STATUS SEM RECARREGAR
       -------------------------------------------------------- */

    function showError(message) {
        actionError.querySelector("span").textContent = message;
        actionError.hidden = false;
    }

    function showInfo(message) {
        const info = document.getElementById("tasksActionInfo");

        if (!info || !message) {
            return;
        }

        actionError.hidden = true;
        info.querySelector("span").textContent = message;
        info.hidden = false;
    }

    /* --------------------------------------------------------
       ATUALIZAR SEM RECARREGAR
       Depois de concluir, aprovar, devolver, reabrir, excluir ou
       editar no painel, a tela busca a própria página no servidor e
       troca só a linha e o cartão das tarefas que mudaram. Filtros,
       rolagem, visão e grupos abertos continuam como estavam.
       -------------------------------------------------------- */

    function freshPlace(fresh, selector) {
        if (selector === ".task-item") {
            const group = fresh.closest(".task-group");
            const target = group && document.querySelector(
                '.task-group[data-client-id="' + group.dataset.clientId + '"] .task-group-body'
            );

            return target ? { container: target, before: null } : null;
        }

        const set = fresh.closest("[data-board-kanban]");
        const column = fresh.closest("[data-kanban-column]");
        let scope = document;

        if (set) {
            scope = document.querySelector('[data-board-kanban="' + set.dataset.boardKanban + '"]');
        }

        const target = scope && column && scope.querySelector(
            '[data-kanban-column="' + column.dataset.kanbanColumn + '"] [data-kanban-cards]'
        );

        return target
            ? { container: target, before: target.querySelector("[data-column-empty]") }
            : null;
    }

    /* Troca uma cópia da tarefa (linha ou cartão). Retorna false
       quando a página nova tem a tarefa num lugar que não existe
       nesta tela (aí é melhor recarregar). */
    function swapTask(doc, selector, taskId) {
        const query = selector + '[data-task-id="' + taskId + '"]';
        const old = document.querySelector(query);
        const fresh = doc.querySelector(query);

        if (!fresh) {
            if (old) {
                old.remove();
            }

            return true;
        }

        const place = freshPlace(fresh, selector);

        if (!place) {
            return false;
        }

        /* Mesma posição da página nova: antes da próxima tarefa que
           também está nesta tela. */
        let before = place.before;
        let next = fresh.nextElementSibling;

        while (next) {
            if (next.matches(selector)) {
                const mine = place.container.querySelector(
                    selector + '[data-task-id="' + next.dataset.taskId + '"]'
                );

                if (mine && mine !== old) {
                    before = mine;
                    break;
                }
            }

            next = next.nextElementSibling;
        }

        const node = document.importNode(fresh, true);

        if (old) {
            old.remove();
        }

        place.container.insertBefore(node, before);

        if (selector === ".task-item") {
            bindRow(node);
        } else {
            bindCardMenus(node);
            bindCardDrag(node);
        }

        return true;
    }

    function refreshTasks(taskIds, message) {
        const url = new URL(window.location.href);

        url.searchParams.delete("message");
        url.searchParams.delete("tarefa");

        return fetch(url.pathname + url.search, { credentials: "same-origin" })
            .then(function (response) {
                if (!response.ok) {
                    throw new Error("refresh");
                }

                return response.text();
            })
            .then(function (html) {
                const doc = new DOMParser().parseFromString(html, "text/html");

                if (!doc.getElementById("tasksPage")) {
                    throw new Error("refresh");
                }

                let ok = true;

                taskIds.filter(Boolean).forEach(function (taskId) {
                    ok = swapTask(doc, ".task-item", taskId) && ok;
                    ok = swapTask(doc, ".kanban-card", taskId) && ok;
                });

                if (!ok) {
                    throw new Error("refresh");
                }

                applyFilters();
                showInfo(message);
            })
            .catch(function () {
                /* Não deu para trocar no lugar: recarrega como antes
                   (os filtros estão no endereço). */
                const next = new URL(window.location.href);

                if (message) {
                    next.searchParams.set("message", message);
                }

                window.location.assign(next.pathname + next.search);
            });
    }

    page.tasksRefresh = refreshTasks;

    /* Aprovar, devolver e excluir pelos formulários da lista e do
       Kanban: envia sem sair da página e atualiza só a tarefa. */
    const ITEM_FORM = /\/tarefas\/([0-9a-f-]{36})\/(aprovar|devolver|excluir)$/i;

    document.addEventListener("submit", function (event) {
        const form = event.target;

        if (event.defaultPrevented || !form || !page.contains(form)) {
            return;
        }

        let action;

        try {
            action = new URL(form.action, window.location.href);
        } catch (error) {
            return;
        }

        const match = action.origin === window.location.origin && action.pathname.match(ITEM_FORM);

        if (!match) {
            return;
        }

        event.preventDefault();

        const taskId = match[1];
        const busy = [findTask(".task-item", taskId), findTask(".kanban-card", taskId)]
            .filter(Boolean);

        busy.forEach(function (element) { element.classList.add("is-busy"); });
        actionError.hidden = true;

        fetch(action.pathname, {
            method: "POST",
            body: new FormData(form),
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" }
        })
            .then(function (response) {
                const type = response.headers.get("Content-Type") || "";

                if (type.indexOf("application/json") !== -1) {
                    return response.json().then(function (result) {
                        if (!response.ok || !result.ok) {
                            throw new Error(result.error || "");
                        }

                        return result.message || "Tarefa atualizada.";
                    });
                }

                if (!response.ok) {
                    throw new Error("");
                }

                /* Rota sem JSON: o aviso vem no endereço do redirect. */
                const params = new URL(response.url).searchParams;

                if (params.get("error")) {
                    throw new Error(params.get("error"));
                }

                return params.get("message") || "Tarefa atualizada.";
            })
            .then(function (message) {
                return refreshTasks([taskId], message);
            })
            .catch(function (error) {
                busy.forEach(function (element) { element.classList.remove("is-busy"); });
                showError(
                    error.message && error.name !== "SyntaxError"
                        ? error.message
                        : "Não foi possível atualizar a tarefa. Recarregue a página e tente de novo."
                );
            });
    });

    /* Ticket #8: a mudança virou um pedido de alteração (quem não edita
       direto). A linha continua com o valor atual. */
    function showPending(result) {
        const info = document.getElementById("tasksActionInfo");

        if (!info || !result.pending) {
            return;
        }

        info.querySelector("span").textContent = result.message;
        info.hidden = false;
    }

    function showLogPrompt(prompt) {
        const box = document.getElementById("logPrompt");

        document.getElementById("logPromptText").textContent =
            'A tarefa "' + prompt.title + '" de ' +
            prompt.client_name + " foi concluída.";

        document.getElementById("logPromptLink").href = prompt.url;

        box.hidden = false;
    }

    document.getElementById("logPromptDismiss").addEventListener(
        "click",
        function () {
            document.getElementById("logPrompt").hidden = true;
        }
    );

    /* Aviso de prazo: só tarefa aberta alerta. */
    function paintDueNote(item, result) {

        const due = item.querySelector("[data-due-box]");
        let note = due.querySelector("[data-due-note]");

        if (!result.due_alert) {
            if (note) {
                note.remove();
            }

            return;
        }

        if (!note) {
            note = document.createElement("span");
            note.setAttribute("data-due-note", "");
            due.appendChild(note);
        }

        note.className = "task-due-note task-due-note-" + result.due_alert;
        note.textContent = result.due_alert_text;

    }

    function paintItem(item, result) {

        item.dataset.status = result.status;
        item.dataset.dueAlert = result.due_alert || "";
        item.classList.toggle("is-completed", result.status === "completed");

        paintDueNote(item, result);
        markCurrentStatus(item);

    }

    /* Troca a classe de cor (task-tag-status-*, task-tag-priority-*). */
    function setTagColor(tag, prefix, value) {
        Array.prototype.slice.call(tag.classList).forEach(function (name) {
            if (name.indexOf(prefix) === 0) {
                tag.classList.remove(name);
            }
        });

        tag.classList.add(prefix + value);
    }

    function paintRow(row, result) {

        const status = result.status;
        const tag = row.querySelector("[data-status-tag]");
        const check = row.querySelector(".task-check");

        paintItem(row, result);

        setTagColor(tag, "task-tag-status-", status);
        tag.querySelector("[data-status-label]").textContent =
            result.status_label || statusLabels[status] || status;

        check.checked = status === "completed";
        check.title = check.checked ? "Reabrir tarefa" : "Concluir tarefa";

    }

    /* Leva o cartão para a coluna do novo status, na mesma ordem do
       servidor: abertas pelo prazo, concluída mais recente no topo. */
    function moveCard(card) {

        const column = board.querySelector(
            '[data-kanban-column="' + card.dataset.status + '"]'
        );

        if (!column) {
            card.remove();
            return;
        }

        const list = column.querySelector("[data-kanban-cards]");
        const cards = list.querySelectorAll(".kanban-card");
        let before = list.querySelector("[data-column-empty]");

        if (card.dataset.status === "completed") {
            before = cards[0] || before;
        } else {
            for (let i = 0; i < cards.length; i += 1) {
                if (
                    cards[i] !== card &&
                    cards[i].dataset.dueSort > card.dataset.dueSort
                ) {
                    before = cards[i];
                    break;
                }
            }
        }

        if (before !== card) {
            list.insertBefore(card, before);
        }

    }

    function paintCard(card, result) {
        paintItem(card, result);
        moveCard(card);
    }

    function markCurrentStatus(item) {
        item.querySelectorAll("[data-set-status]").forEach(function (option) {
            option.classList.toggle(
                "is-current", option.dataset.setStatus === item.dataset.status
            );
        });
    }

    function findTask(selector, taskId) {
        return document.querySelector(
            selector + '[data-task-id="' + taskId + '"]'
        );
    }

    /* `item` é a linha ou o cartão onde a pessoa agiu; os dois são
       atualizados juntos. */
    function setStatus(item, status) {

        const row = findTask(".task-item", item.dataset.taskId);
        const card = findTask(".kanban-card", item.dataset.taskId);
        const check = row && row.querySelector(".task-check");
        const busy = [row, card].filter(Boolean);

        if (item.dataset.status === status) {
            if (check) {
                check.checked = status === "completed";
            }

            return;
        }

        /* Cobrança ao cliente: confirma antes de concluir (senão, Renovar). */
        if (status === "completed" && window.taskRenewConfirmComplete
            && !window.taskRenewConfirmComplete(item)) {
            if (check) {
                check.checked = false;
            }

            return;
        }

        const body = new FormData();

        body.append("status", status);

        busy.forEach(function (element) {
            element.classList.add("is-busy");
        });
        actionError.hidden = true;

        fetch(taskUrl("Status", item.dataset.taskId), {
            method: "POST",
            body: body,
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" }
        })
            .then(function (response) {
                return response.json().then(function (result) {
                    if (!response.ok || !result.ok) {
                        throw new Error(result.error || "");
                    }

                    return result;
                });
            })
            .then(function (result) {

                /* Reabrir uma tarefa arquivada a devolve para a lista
                   do dia a dia: ela sai desta tela. */
                if (isArchivedView && result.status !== "completed") {
                    busy.forEach(function (element) {
                        element.remove();
                    });
                } else {
                    if (row) {
                        paintRow(row, result);
                    }

                    if (card) {
                        paintCard(card, result);
                    }
                }

                if (result.log_prompt) {
                    showLogPrompt(result.log_prompt);
                }

                applyFilters();

            })
            .catch(function (error) {

                /* Volta a caixinha para o estado real da tarefa. */
                if (check) {
                    check.checked = row.dataset.status === "completed";
                }

                showError(
                    error.message && error.name !== "SyntaxError"
                        ? error.message
                        : "Não foi possível atualizar a tarefa. " +
                          "Recarregue a página e tente de novo."
                );

            })
            .then(function () {
                busy.forEach(function (element) {
                    element.classList.remove("is-busy");
                });
            });

    }

    /* Tarefa de um board: concluir, aprovar, devolver ou reabrir a
       etapa (routes/tasks.py, acao_etapa_tarefa). A linha e o cartão
       são trocados pela versão nova, sem recarregar a página. */
    const STAGE_ACTIONS = { advance: "avancar", "return": "devolver", reopen: "reabrir" };

    function stageAction(item, action) {
        const body = new FormData();

        if (action === "return") {
            const reason = window.prompt(
                "O que precisa ser ajustado em \"" + item.dataset.title + "\"?"
            );

            if (!reason || !reason.trim()) {
                return Promise.resolve(false);
            }

            body.append("reason", reason.trim());
        }

        const url = (page.dataset.urlStage || "")
            .replace(ZERO_ID, item.dataset.taskId)
            .replace("__ACTION__", STAGE_ACTIONS[action]);

        [findTask(".task-item", item.dataset.taskId), findTask(".kanban-card", item.dataset.taskId)]
            .filter(Boolean)
            .forEach(function (element) { element.classList.add("is-busy"); });
        actionError.hidden = true;

        return fetch(url, {
            method: "POST",
            body: body,
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" }
        })
            .then(function (response) {
                return response.json().then(function (result) {
                    if (!response.ok || !result.ok) {
                        throw new Error(result.error || "");
                    }
                    return result;
                });
            })
            .then(function (result) {
                return refreshTasks([item.dataset.taskId], result.message || "Tarefa atualizada.")
                    .then(function () { return true; });
            })
            .catch(function (error) {
                document.querySelectorAll(".is-busy").forEach(function (element) {
                    element.classList.remove("is-busy");
                });
                showError(
                    error.message && error.name !== "SyntaxError"
                        ? error.message
                        : "Não foi possível atualizar a tarefa. Recarregue a página e tente de novo."
                );
                return false;
            });
    }

    document.addEventListener("click", function (event) {
        const option = event.target.closest("[data-stage-action]");
        const item = option && option.closest("[data-task-id]");

        if (item) {
            stageAction(item, option.dataset.stageAction);
        }
    });

    /* Ticket #13: marcar ou desfazer "Não realizada". A tarefa é
       atualizada no lugar, sem recarregar a página. */
    function notDoneAction(item, mark) {
        if (mark && !window.confirm(
            "Marcar \"" + item.dataset.title + "\" como não realizada? " +
            "Ela fica registrada e as próximas da recorrência continuam."
        )) {
            return;
        }

        const body = new FormData();
        body.append("status", mark ? "not_done" : "pending");

        [findTask(".task-item", item.dataset.taskId), findTask(".kanban-card", item.dataset.taskId)]
            .filter(Boolean)
            .forEach(function (element) { element.classList.add("is-busy"); });
        actionError.hidden = true;

        fetch(taskUrl("Status", item.dataset.taskId), {
            method: "POST",
            body: body,
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" }
        })
            .then(function (response) {
                return response.json().then(function (result) {
                    if (!response.ok || !result.ok) {
                        throw new Error(result.error || "");
                    }
                    return result;
                });
            })
            .then(function (result) {
                return refreshTasks([item.dataset.taskId], result.message || "Tarefa atualizada.");
            })
            .catch(function (error) {
                document.querySelectorAll(".is-busy").forEach(function (element) {
                    element.classList.remove("is-busy");
                });
                showError(
                    error.message && error.name !== "SyntaxError"
                        ? error.message
                        : "Não foi possível atualizar a tarefa. Recarregue a página e tente de novo."
                );
            });
    }

    document.addEventListener("click", function (event) {
        const option = event.target.closest("[data-not-done]");
        const item = option && option.closest("[data-task-id]");

        if (item) {
            notDoneAction(item, option.dataset.notDone === "mark");
        }
    });

    /* Clicar na linha ou no cartão abre a tarefa. Caixinha, menu e
       links continuam funcionando, e selecionar texto não navega. */
    function openOnClick(item) {
        item.addEventListener("click", function (event) {

            if (event.target.closest(
                "a, button, form, input, select, textarea, label, " +
                ".dropdown-menu, .task-subtasks-panel"
            )) {
                return;
            }

            if (window.getSelection().toString()) {
                return;
            }

            window.location.href = withReturn(item.dataset.href);

        });
    }

    /* --------------------------------------------------------
       PRIORIDADE SEM ABRIR A TAREFA
       -------------------------------------------------------- */

    const priorityLabels = window.TASK_PRIORITY_LABELS || {};

    function markCurrentPriority(item) {
        item.querySelectorAll("[data-set-priority]").forEach(function (option) {
            option.classList.toggle(
                "is-current", option.dataset.setPriority === item.dataset.priority
            );
        });
    }

    function paintPriority(item, priority) {
        const tag = item.querySelector("[data-priority-tag]");

        item.dataset.priority = priority;

        if (tag) {
            setTagColor(tag, "task-tag-priority-", priority);
            tag.querySelector("[data-priority-label]").textContent =
                priorityLabels[priority] || priority;
        }

        markCurrentPriority(item);
    }

    function postForm(url, fields) {
        const body = new FormData();

        Object.keys(fields).forEach(function (name) {
            [].concat(fields[name]).forEach(function (value) {
                body.append(name, value);
            });
        });

        actionError.hidden = true;

        return fetch(url, {
            method: "POST",
            body: body,
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" }
        }).then(function (response) {
            return response.json().then(function (result) {
                if (!response.ok || !result.ok) {
                    throw new Error(result.error || "");
                }

                return result;
            });
        });
    }

    function failMessage(error, fallback) {
        return error.message && error.name !== "SyntaxError" ? error.message : fallback;
    }

    /* --------------------------------------------------------
       DUPLICAR (ícone na linha e item do menu): confirma e abre a cópia
       -------------------------------------------------------- */

    document.addEventListener("click", function (event) {
        const button = event.target.closest("[data-duplicate]");
        const item = button && button.closest("[data-task-id]");

        if (!item) {
            return;
        }

        event.preventDefault();

        if (!window.confirm("Tem certeza que deseja duplicar esta tarefa?")) {
            return;
        }

        const form = document.createElement("form");
        form.method = "POST";
        form.action = taskUrl("Duplicate", item.dataset.taskId);

        const next = document.createElement("input");
        next.type = "hidden";
        next.name = "next";
        next.value = window.location.pathname + window.location.search;
        form.appendChild(next);

        document.body.appendChild(form);
        form.submit();
    });

    /* --------------------------------------------------------
       TEMPO ESTIMADO DIRETO NA LISTA
       -------------------------------------------------------- */

    function openEstimateEditor(button) {
        const row = button.closest(".task-item");

        if (!row || button.hidden) {
            return;
        }

        const current = parseFloat(row.dataset.estimate) || 0;
        const input = document.createElement("input");

        input.type = "number";
        input.min = "0.5";
        input.step = "0.5";
        input.className = "task-estimate-input";
        input.value = current ? String(current) : "";
        input.placeholder = "h";
        input.setAttribute("aria-label", "Tempo estimado em horas");

        button.hidden = true;
        button.after(input);
        input.focus();
        input.select();

        let done = false;

        function close() {
            done = true;
            input.remove();
            button.hidden = false;
        }

        function save() {
            if (done) {
                return;
            }

            const value = input.value.trim().replace(",", ".");

            if (!value || parseFloat(value) === current) {
                close();
                return;
            }

            done = true;
            input.disabled = true;

            postForm(taskUrl("Estimate", row.dataset.taskId), { estimated_hours: value })
                .then(function (result) {
                    row.dataset.estimate = String(result.estimated_hours);
                    button.textContent = result.estimated_hours_label || "—";
                    applyFilters();
                })
                .catch(function (error) {
                    showError(failMessage(error, "Não foi possível salvar o tempo estimado."));
                })
                .finally(function () {
                    input.remove();
                    button.hidden = false;
                });
        }

        input.addEventListener("keydown", function (event) {
            if (event.key === "Enter") {
                event.preventDefault();
                save();
            } else if (event.key === "Escape") {
                event.preventDefault();
                close();
            }
        });
        input.addEventListener("blur", save);
    }

    document.addEventListener("click", function (event) {
        const button = event.target.closest("[data-estimate-edit]");

        if (button) {
            event.preventDefault();
            event.stopPropagation();
            openEstimateEditor(button);
        }
    });

    function setPriority(item, priority) {
        if (item.dataset.priority === priority) {
            return;
        }

        const taskId = item.dataset.taskId;
        const copies = [findTask(".task-item", taskId), findTask(".kanban-card", taskId)]
            .filter(Boolean);

        postForm(taskUrl("Priority", item.dataset.taskId), { priority: priority })
            .then(function (result) {
                copies.forEach(function (copy) {
                    paintPriority(copy, result.priority);
                });

                applyFilters();
            })
            .catch(function (error) {
                showError(failMessage(
                    error,
                    "Não foi possível mudar a prioridade. Recarregue a página e tente de novo."
                ));
            });
    }



    /* --------------------------------------------------------
       RESPONSÁVEIS SEM ABRIR A TAREFA
       Clicar nos avatares abre a lista de pessoas da tarefa: tirar
       alguém ou "+ Adicionar pessoa" salva na hora.
       -------------------------------------------------------- */

    function peopleCell(people) {
        const wrap = document.createDocumentFragment();
        const avatars = document.createElement("span");

        avatars.className = "task-avatars";
        avatars.setAttribute("aria-hidden", "true");

        people.slice(0, 3).forEach(function (person) {
            const node = document.createElement("span");
            node.className = "task-avatar";

            if (person.avatar_url) {
                const img = document.createElement("img");
                img.src = person.avatar_url;
                img.alt = "";
                node.appendChild(img);
            } else {
                node.textContent = (person.name || "?").charAt(0).toUpperCase();
            }

            avatars.appendChild(node);
        });

        if (people.length > 3) {
            const more = document.createElement("span");
            more.className = "task-avatar task-avatar-more";
            more.textContent = "+" + (people.length - 3);
            avatars.appendChild(more);
        }

        const names = document.createElement("span");
        names.className = "task-assignee-name";
        names.textContent = people.map(function (person) { return person.name; }).join(" e ");

        wrap.appendChild(avatars);
        wrap.appendChild(names);

        return wrap;
    }

    /* Destaque de "outra pessoa criou para mim": depende de quem está
       na tarefa, então é refeito quando os responsáveis mudam. */
    function syncAddedBy(item) {
        const forMe = Boolean(item.dataset.createdBy) &&
            item.dataset.createdBy !== currentUser &&
            hasPerson(item.dataset, currentUser);
        const badge = item.querySelector("[data-added-by]");

        item.classList.toggle("is-added-for-me", forMe);

        if (badge) {
            badge.hidden = !forMe;
        }
    }

    function paintPeople(item, result) {
        const toggle = item.querySelector("[data-people-toggle]");

        item.dataset.assignedTo = result.assigned_to;
        item.dataset.assignees = " " + result.assignee_ids.join(" ") + " ";
        item.dataset.assigneeName = result.assignee_names;
        item.dataset.people = JSON.stringify(result.assignees);
        syncAddedBy(item);

        if (toggle) {
            toggle.replaceChildren(peopleCell(result.assignees));
            toggle.title = result.assignee_names + ": clique para adicionar ou tirar pessoas";
        }
    }

    function bindPeopleMenu(item) {
        const toggle = item.querySelector("[data-people-toggle]");

        if (!toggle || !window.PeopleEditor) {
            return;
        }

        const menu = item.querySelector("[data-people-menu]");

        toggle.addEventListener("show.bs.dropdown", function () {
            const title = document.createElement("div");
            const body = document.createElement("div");

            title.className = "task-people-title";
            title.textContent = "Responsáveis";
            body.className = "people-editor";
            menu.replaceChildren(title, body);

            const editor = window.PeopleEditor(body, {
                users: window.TASK_USERS || [],
                selected: JSON.parse(item.dataset.people || "[]"),
                inputName: null,
                minOne: true,
                onChange: function (ids, previous) {
                    body.classList.add("is-busy");

                    postForm(taskUrl("People", item.dataset.taskId), { assignee_ids: ids })
                        .then(function (result) {
                            const taskId = item.dataset.taskId;

                            [findTask(".task-item", taskId), findTask(".kanban-card", taskId)]
                                .filter(Boolean)
                                .forEach(function (copy) {
                                    paintPeople(copy, result);
                                });

                            if (result.pending) {
                                editor.set(previous);
                                showPending(result);
                            }

                            applyFilters();
                        })
                        .catch(function (error) {
                            editor.set(previous);
                            showError(failMessage(
                                error,
                                "Não foi possível mudar os responsáveis. Recarregue a página e tente de novo."
                            ));
                        })
                        .then(function () {
                            body.classList.remove("is-busy");
                        });
                }
            });

            /* Já com o "+ Adicionar pessoa" pronto para escolher. */
            setTimeout(function () {
                const add = body.querySelector(".people-add");

                if (add && !add.hidden) {
                    add.focus();
                }
            }, 0);
        });
    }

    /* O cartão não pode ser arrastado enquanto a pessoa escolhe uma
       opção de menu ou mexe num campo aberto dentro dele (prazo,
       título ou subtarefas). */
    function refreshDraggable(card) {
        if (card) {
            card.setAttribute(
                "draggable",
                card.querySelector(".task-subtasks-panel, .task-title-editor, .task-due-editor, .kanban-approval-reject[open]")
                    ? "false"
                    : "true"
            );
        }
    }

    function bindCardMenus(card) {
        card.addEventListener("show.bs.dropdown", function () {
            card.setAttribute("draggable", "false");
        });

        /* "Devolver" aberto: dá para digitar o motivo sem arrastar. */
        const reject = card.querySelector(".kanban-approval-reject");

        if (reject) {
            reject.addEventListener("toggle", function () {
                refreshDraggable(card);
            });
        }

        card.addEventListener("hidden.bs.dropdown", function () {
            refreshDraggable(card);
        });
    }

    document.querySelectorAll(".kanban-card").forEach(bindCardMenus);

    function copiesOf(taskId) {
        return [findTask(".task-item", taskId), findTask(".kanban-card", taskId)]
            .filter(Boolean);
    }

    /* --------------------------------------------------------
       MENUS (status, prioridade e "...")
       Cada tarefa tem só o recipiente vazio; ao abrir, o conteúdo vem
       do <template> da página com os dados daquela tarefa. Os cliques
       nas opções são tratados aqui, num lugar só.
       -------------------------------------------------------- */

    const menuTemplates = {
        status: document.getElementById("taskMenuStatus"),
        priority: document.getElementById("taskMenuPriority"),
        actions: document.getElementById("taskMenuActions")
    };

    function fillMenu(menu, item) {
        const template = menu.dataset.menu === "status" && item.dataset.boardId
            ? document.getElementById("taskMenuStage")
            : menuTemplates[menu.dataset.menu];
        const taskId = item.dataset.taskId;
        const status = item.dataset.status;

        if (!template) {
            return;
        }

        menu.replaceChildren(template.content.cloneNode(true));

        menu.querySelectorAll("[data-needs-approval]").forEach(function (entry) {
            if (item.dataset.approval !== "1") {
                entry.remove();
            }
        });

        menu.querySelectorAll("[data-only-stage-kind]").forEach(function (entry) {
            const kind = item.dataset.stageKind === "final" ||
                item.dataset.stageKind === "approval"
                ? item.dataset.stageKind
                : "work";

            if (entry.dataset.onlyStageKind !== kind) {
                entry.remove();
            }
        });

        menu.querySelectorAll("[data-only-status]").forEach(function (entry) {
            if (entry.dataset.onlyStatus !== status) {
                entry.remove();
            }
        });

        /* Ticket #13: "Não realizada" só em ocorrência de recorrente
           aberta. Já marcada, as ações da etapa saem (só desfazer). */
        menu.querySelectorAll("[data-needs-recurrence]").forEach(function (entry) {
            if (item.dataset.recurring !== "1" || status === "not_done" ||
                status === "cancelled") {
                entry.remove();
            }
        });

        if (status === "not_done") {
            menu.querySelectorAll("[data-only-stage-kind]").forEach(function (entry) {
                entry.remove();
            });
        }

        if (status === "cancelled") {
            menu.querySelectorAll("[data-not-cancelled]").forEach(function (entry) {
                entry.remove();
            });
        }

        menu.querySelectorAll(
            item.dataset.blocked ? "[data-only-unblocked]" : "[data-only-blocked]"
        ).forEach(function (entry) {
            entry.remove();
        });

        menu.querySelectorAll('a[href^="__EDIT__"]').forEach(function (link) {
            link.href = taskUrl("Edit", taskId) + link.getAttribute("href").slice(8);
        });

        menu.querySelectorAll('form[action="__DELETE__"]').forEach(function (form) {
            form.action = taskUrl("Delete", taskId);
        });

        markCurrentStatus(item);
        markCurrentPriority(item);
    }

    document.addEventListener("show.bs.dropdown", function (event) {
        const toggle = event.target;
        const menu = toggle.nextElementSibling;
        const item = toggle.closest("[data-task-id]");

        if (menu && item && menu.dataset.menu) {
            fillMenu(menu, item);
        }
    });

    /* --------------------------------------------------------
       IMPEDIMENTO
       "Marcar/Editar impedimento" abre o modal (um só na página);
       "Tirar impedimento" salva na hora. A etiqueta 🚧 da linha e do
       cartão se atualiza sem recarregar.
       -------------------------------------------------------- */

    const blockModal = document.getElementById("blockModal");
    const blockForm = document.getElementById("blockForm");
    const blockError = document.getElementById("blockError");
    let blockItem = null;

    function paintBlock(item, result) {
        const reason = result.blocked_reason || "";
        const container = item.querySelector(".task-cell-title, .kanban-card-tags");
        let badge = item.querySelector("[data-blocked-badge]");

        item.dataset.blocked = reason;
        item.dataset.blockedNote = result.blocked_note || "";

        if (!reason) {
            if (badge) {
                badge.remove();
            }
            return;
        }

        if (!badge) {
            badge = document.createElement("span");
            badge.className = "task-planning task-blocked";
            badge.setAttribute("data-blocked-badge", "");
            container.insertBefore(badge, container.querySelector(".task-planning"));
        }

        badge.textContent = "🚧 Impedida · " + result.blocked_reason_label;
        badge.title = "Impedida: " + result.blocked_reason_label +
            (result.blocked_note ? ", " + result.blocked_note : "") +
            (result.blocked_by_name ? " (marcado por " + result.blocked_by_name + ")" : "");
    }

    function saveBlock(item, reason, note) {
        return postForm(taskUrl("Block", item.dataset.taskId), {
            blocked_reason: reason,
            blocked_note: note
        }).then(function (result) {
            const taskId = item.dataset.taskId;

            [findTask(".task-item", taskId), findTask(".kanban-card", taskId)]
                .filter(Boolean)
                .forEach(function (copy) {
                    paintBlock(copy, result);
                });

            applyFilters();
        });
    }

    function openBlockModal(item) {
        blockItem = item;
        blockForm.blocked_reason.value = item.dataset.blocked || "";
        blockForm.blocked_note.value = item.dataset.blockedNote || "";
        blockError.hidden = true;
        document.getElementById("blockModalTask").textContent = item.dataset.title || "";

        window.bootstrap.Modal.getOrCreateInstance(blockModal).show();
    }

    if (blockForm) {
        blockModal.addEventListener("shown.bs.modal", function () {
            blockForm.blocked_reason.focus();
        });

        blockForm.addEventListener("submit", function (event) {
            event.preventDefault();

            if (!blockItem) {
                return;
            }

            blockError.hidden = true;
            blockForm.classList.add("is-busy");

            saveBlock(blockItem, blockForm.blocked_reason.value, blockForm.blocked_note.value)
                .then(function () {
                    window.bootstrap.Modal.getOrCreateInstance(blockModal).hide();
                })
                .catch(function (error) {
                    blockError.textContent = failMessage(
                        error, "Não foi possível salvar o impedimento. Tente de novo."
                    );
                    blockError.hidden = false;
                })
                .then(function () {
                    blockForm.classList.remove("is-busy");
                });
        });
    }

    document.addEventListener("click", function (event) {
        const open = event.target.closest("[data-block-open]");
        const clear = event.target.closest("[data-block-clear]");
        const item = (open || clear) && (open || clear).closest("[data-task-id]");

        if (!item) {
            return;
        }

        if (open) {
            openBlockModal(item);
            return;
        }

        saveBlock(item, "", "").catch(function (error) {
            showError(failMessage(
                error, "Não foi possível tirar o impedimento. Recarregue a página e tente de novo."
            ));
        });
    });

    /* --------------------------------------------------------
       TÍTULO SEM ABRIR A TAREFA
       O lápis (ou "Renomear" no menu) troca o título por um campo:
       Enter ou clicar fora salva, Esc desiste. A linha e o cartão da
       mesma tarefa se atualizam juntos.
       -------------------------------------------------------- */

    const maxTitleLength = Number(page.dataset.maxTitleLength) || 255;

    function paintTitle(item, title) {
        const previous = item.dataset.title || "";
        const link = item.querySelector("[data-title-text]");

        /* A busca começa pelo título (em minúsculas). */
        item.dataset.search = title.toLowerCase() +
            (item.dataset.search || "").slice(previous.toLowerCase().length);
        item.dataset.title = title;
        item.searchText = null;

        if (link) {
            link.textContent = title;

            if (link.hasAttribute("title")) {
                link.title = title;
            }
        }
    }

    function openTitleEditor(item) {
        const line = item.querySelector(".task-title-line");

        if (!line || line.querySelector(".task-title-editor")) {
            return;
        }

        const card = item.classList.contains("kanban-card") ? item : null;
        const editor = document.createElement("form");
        const field = document.createElement("textarea");
        const hint = document.createElement("small");
        let finished = false;

        editor.className = "task-title-editor";
        field.className = "form-control form-control-sm task-title-input";
        field.rows = 1;
        field.maxLength = maxTitleLength;
        field.value = item.dataset.title || "";
        field.setAttribute("aria-label", "Novo título da tarefa");
        hint.className = "task-title-hint";
        hint.textContent = "Enter salva · Esc cancela";

        editor.appendChild(field);
        editor.appendChild(hint);
        line.classList.add("is-editing");
        line.appendChild(editor);
        refreshDraggable(card);

        /* O campo cresce com o texto, como o título na lista. */
        function fit() {
            field.style.height = "auto";
            field.style.height = field.scrollHeight + "px";
        }

        function close() {
            editor.remove();
            line.classList.remove("is-editing");
            refreshDraggable(card);
        }

        function finish(save) {
            if (finished) {
                return;
            }

            finished = true;

            const title = field.value.replace(/\s+/g, " ").trim();

            if (!save || !title || title === item.dataset.title) {
                close();
                return;
            }

            editor.classList.add("is-busy");
            field.readOnly = true;

            postForm(taskUrl("Title", item.dataset.taskId), { title: title })
                .then(function (result) {
                    copiesOf(item.dataset.taskId).forEach(function (copy) {
                        paintTitle(copy, result.title);
                    });

                    close();
                    applyFilters();
                })
                .catch(function (error) {
                    close();
                    showError(failMessage(
                        error, "Não foi possível renomear a tarefa. Recarregue a página e tente de novo."
                    ));
                });
        }

        field.addEventListener("input", fit);

        field.addEventListener("keydown", function (event) {
            if (event.key === "Enter") {
                event.preventDefault();
                finish(true);
            } else if (event.key === "Escape") {
                event.preventDefault();
                finish(false);
            }
        });

        field.addEventListener("blur", function () {
            finish(true);
        });

        editor.addEventListener("submit", function (event) {
            event.preventDefault();
            finish(true);
        });

        fit();
        field.focus();
        field.select();
    }


    /* --------------------------------------------------------
       SUBTAREFAS
       O contador "☑ 2/5" (ou "Subtarefas" no menu) abre a checklist
       ali mesmo: embaixo da linha ou dentro do cartão. Cada mudança
       salva na hora (task_subtasks.js) e atualiza o contador da linha
       e do cartão.
       -------------------------------------------------------- */

    const subtaskData = window.TASK_SUBTASKS || {};
    const maxSubtaskLength = Number(page.dataset.maxSubtaskLength) || 255;

    function paintSubtaskChip(item, done, total) {
        const open = Boolean(item.querySelector(".task-subtasks-panel"));
        let chip = item.querySelector("[data-subtasks-toggle]");

        if (!total) {
            if (chip) {
                chip.remove();
            }

            return;
        }

        if (!chip) {
            const container = item.querySelector(".task-cell-title, .kanban-card-tags");

            chip = document.createElement("button");
            chip.type = "button";
            chip.className = "task-subtasks-chip";
            chip.setAttribute("data-subtasks-toggle", "");
            chip.innerHTML =
                '<i class="bi bi-check2-square" aria-hidden="true"></i>' +
                "<span data-subtasks-count></span>" +
                '<span class="task-subtasks-meter" aria-hidden="true"><span></span></span>';

            /* Mesmo lugar do servidor: antes dos comentários e das etiquetas. */
            container.insertBefore(chip, container.querySelector(
                ":scope > .task-comments, :scope > .task-private, :scope > .task-planning"
            ));
        }

        chip.classList.toggle("is-complete", done === total);
        chip.querySelector("[data-subtasks-count]").textContent = done + "/" + total;
        chip.querySelector(".task-subtasks-meter span").style.width =
            Math.round(100 * done / total) + "%";
        chip.title = "Subtarefas: " + done + " de " + total + " concluídas. Clique para " +
            (open ? "fechar." : "ver.");
        chip.setAttribute("aria-expanded", open ? "true" : "false");
    }

    function subtaskCounts(list) {
        return {
            done: list.filter(function (item) { return item.done; }).length,
            total: list.length
        };
    }

    function syncSubtasks(taskId, result, source) {
        subtaskData[taskId] = result.subtasks;

        copiesOf(taskId).forEach(function (copy) {
            const panel = copy.querySelector(".task-subtasks-panel");

            copy.dataset.searchSubtasks = result.subtasks
                .map(function (item) { return item.title; })
                .join(" ")
                .toLowerCase();
            copy.searchText = null;

            paintSubtaskChip(copy, result.done, result.total);

            /* A outra cópia aberta (lista e Kanban) mostra o mesmo. */
            if (panel && panel !== source && panel.subtaskList) {
                panel.subtaskList.set(result.subtasks);
            }
        });

        if (value(searchInput)) {
            applyFilters();
        }
    }

    function closeSubtasks(item) {
        const panel = item.querySelector(".task-subtasks-panel");

        if (!panel) {
            return;
        }

        const counts = subtaskCounts(subtaskData[item.dataset.taskId] || []);
        const chip = item.querySelector("[data-subtasks-toggle]");

        panel.remove();
        refreshDraggable(item.classList.contains("kanban-card") ? item : null);
        paintSubtaskChip(item, counts.done, counts.total);

        if (chip && chip.isConnected) {
            chip.focus();
        }
    }

    function openSubtasks(item, focusAdd) {
        const taskId = item.dataset.taskId;
        const current = item.querySelector(".task-subtasks-panel");
        const card = item.classList.contains("kanban-card") ? item : null;

        if (current) {
            if (focusAdd && current.subtaskList) {
                current.subtaskList.focus();
            }

            return;
        }

        const panel = document.createElement("div");
        panel.className = "task-subtasks-panel";

        if (card) {
            card.insertBefore(panel, card.querySelector(".kanban-card-footer"));
        } else {
            item.appendChild(panel);
        }

        refreshDraggable(card);

        window.SubtaskList(panel, {
            url: taskUrl("Subtasks", taskId),
            subtasks: subtaskData[taskId] || [],
            clients: window.TASK_CLIENTS || [],
            maxLength: maxSubtaskLength,
            autofocus: focusAdd,
            onClose: function () {
                closeSubtasks(item);
            },
            onChange: function (result) {
                syncSubtasks(taskId, result, panel);
            }
        });

        const counts = subtaskCounts(subtaskData[taskId] || []);
        paintSubtaskChip(item, counts.done, counts.total);
    }

    document.addEventListener("click", function (event) {
        const target = event.target.closest(
            "[data-title-edit], [data-title-open], [data-subtasks-toggle], [data-subtasks-open]"
        );
        const item = target && target.closest("[data-task-id]");

        if (!item) {
            return;
        }

        /* Depois do clique, para o menu "..." terminar de fechar antes
           de o campo receber o foco. */
        setTimeout(function () {
            if (target.matches("[data-title-edit], [data-title-open]")) {
                openTitleEditor(item);
            } else if (target.matches("[data-subtasks-open]")) {
                openSubtasks(item, true);
            } else if (item.querySelector(".task-subtasks-panel")) {
                closeSubtasks(item);
            } else {
                openSubtasks(item, false);
            }
        }, 0);
    });

    document.addEventListener("click", function (event) {
        const option = event.target.closest("[data-set-status], [data-set-priority]");
        const item = option && option.closest("[data-task-id]");

        if (!item) {
            return;
        }

        if (option.dataset.setStatus) {
            setStatus(item, option.dataset.setStatus);
        } else {
            setPriority(item, option.dataset.setPriority);
        }
    });

    function bindRow(row) {

        bindPeopleMenu(row);
        openOnClick(row);

        row.querySelector(".task-check").addEventListener(
            "change",
            function (event) {
                if (row.dataset.boardId) {
                    /* Marcar conclui a etapa atual; desmarcar reabre. */
                    stageAction(row, event.target.checked ? "advance" : "reopen")
                        .then(function (done) {
                            if (!done) {
                                event.target.checked = !event.target.checked;
                            }
                        });
                    return;
                }

                setStatus(row, event.target.checked ? "completed" : "pending");
            }
        );

    }

    document.querySelectorAll(".task-item").forEach(bindRow);


    /* --------------------------------------------------------
       PRAZO SEM ABRIR A TAREFA
       Clicar na data (ou no lápis) abre um campo de data e hora. Ao
       salvar, a linha e o cartão da mesma tarefa se atualizam.
       -------------------------------------------------------- */

    let openDueEditor = null;

    function closeDueEditor() {
        if (!openDueEditor) {
            return;
        }

        const card = openDueEditor.closest(".kanban-card");

        openDueEditor.remove();
        openDueEditor = null;
        refreshDraggable(card);
    }

    function paintDue(item, result) {
        item.dataset.dueIso = result.due_iso;
        item.dataset.dueSort = result.due_iso;
        item.dataset.dueAlert = result.due_alert || "";

        const button = item.querySelector("[data-due-edit]");

        button.dataset.dueInput = result.due_input;
        button.querySelector("[data-due-text]").textContent =
            button.dataset.dueFormat === "short" ? result.due_short : result.due_long;

        paintDueNote(item, result);
    }

    function openDueEditorFor(button) {
        closeDueEditor();

        const item = button.closest("[data-task-id]");
        const card = item.classList.contains("kanban-card") ? item : null;
        const editor = document.createElement("form");

        /* Na lista o campo flutua sob a data; no Kanban, a coluna rola e
           cortaria o campo, então ele entra no próprio cartão. */
        const host = card || button.closest("[data-due-box]");

        editor.className = "task-due-editor";
        editor.innerHTML =
            '<label class="visually-hidden" for="dueEditorInput">Novo prazo</label>' +
            '<input type="datetime-local" id="dueEditorInput" class="form-control form-control-sm" required>' +
            '<div class="task-due-editor-actions">' +
            '<button type="submit" class="btn btn-primary btn-sm">Salvar</button>' +
            '<button type="button" class="btn btn-light btn-sm" data-due-cancel>Cancelar</button>' +
            "</div>";

        const input = editor.querySelector("input");
        input.value = button.dataset.dueInput || "";

        /* O cartão do Kanban não pode ser arrastado enquanto edita. */
        if (card) {
            card.setAttribute("draggable", "false");
        }

        editor.querySelector("[data-due-cancel]").addEventListener("click", closeDueEditor);

        editor.addEventListener("keydown", function (event) {
            if (event.key === "Escape") {
                closeDueEditor();
                button.focus();
            }
        });

        editor.addEventListener("submit", function (event) {
            event.preventDefault();

            const body = new FormData();
            body.append("due_date", input.value);

            editor.classList.add("is-busy");
            actionError.hidden = true;

            fetch(taskUrl("Due", item.dataset.taskId), {
                method: "POST",
                body: body,
                credentials: "same-origin",
                headers: { "X-Requested-With": "fetch" }
            })
                .then(function (response) {
                    return response.json().then(function (result) {
                        if (!response.ok || !result.ok) {
                            throw new Error(result.error || "");
                        }

                        return result;
                    });
                })
                .then(function (result) {
                    const taskId = item.dataset.taskId;
                    const row = findTask(".task-item", taskId);
                    const kanbanCard = findTask(".kanban-card", taskId);

                    closeDueEditor();

                    if (row) {
                        paintDue(row, result);
                    }

                    if (kanbanCard) {
                        paintDue(kanbanCard, result);
                        moveCard(kanbanCard);
                    }

                    showPending(result);

                    applyFilters();
                })
                .catch(function (error) {
                    editor.classList.remove("is-busy");

                    showError(
                        error.message && error.name !== "SyntaxError"
                            ? error.message
                            : "Não foi possível mudar o prazo. Recarregue a página e tente de novo."
                    );
                });
        });

        host.appendChild(editor);
        openDueEditor = editor;
        input.focus();
    }

    document.querySelectorAll("[data-due-edit]").forEach(function (button) {
        button.addEventListener("click", function (event) {
            event.stopPropagation();
            openDueEditorFor(button);
        });
    });

    /* Clicar fora fecha sem salvar. */
    document.addEventListener("click", function (event) {
        if (openDueEditor && !openDueEditor.contains(event.target)) {
            closeDueEditor();
        }
    });


    /* --------------------------------------------------------
       KANBAN: arrastar o cartão para outra coluna muda o status
       (no celular, o menu "..." do cartão faz o mesmo)
       -------------------------------------------------------- */

    let dragged = null;

    function clearDropTargets() {
        columns.forEach(function (column) {
            column.classList.remove("is-drop-target", "is-next-target", "is-back-target", "is-locked");
        });
    }

    /* Tarefa de board: a coluna da próxima etapa DESTA tarefa (pode
       pular colunas, quando ela não tem todas as etapas do board) e,
       numa aprovação, a coluna para onde ela devolve. */
    function stageTargets(card) {
        const set = card.closest("[data-board-kanban]") || document;

        function columnOf(stageId) {
            return stageId
                ? set.querySelector('.kanban-column[data-kanban-column="' + stageId + '"]')
                : null;
        }

        return {
            next: columnOf(card.dataset.nextStage),
            back: card.dataset.stageKind === "approval" ? columnOf(card.dataset.backStage) : null
        };
    }

    function bindCardDrag(card) {

        bindPeopleMenu(card);
        openOnClick(card);

        card.addEventListener("dragstart", function (event) {
            dragged = card;
            card.classList.add("is-dragging");
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", card.dataset.taskId);

            /* Mostra para onde dá para soltar: a próxima etapa acende,
               as outras colunas ficam apagadas. */
            if (card.dataset.boardId) {
                const targets = stageTargets(card);
                const from = card.closest(".kanban-column");

                columns.forEach(function (column) {
                    if (column === targets.next) {
                        column.classList.add("is-next-target");
                    } else if (column === targets.back) {
                        column.classList.add("is-back-target");
                    } else if (column !== from) {
                        column.classList.add("is-locked");
                    }
                });
            }
        });

        card.addEventListener("dragend", function () {
            card.classList.remove("is-dragging");
            dragged = null;
            clearDropTargets();
        });

    }

    document.querySelectorAll(".kanban-card").forEach(bindCardDrag);

    columns.forEach(function (column) {

        column.addEventListener("dragover", function (event) {
            if (!dragged) {
                return;
            }

            event.preventDefault();
            event.dataTransfer.dropEffect = "move";
            column.classList.add("is-drop-target");
        });

        column.addEventListener("dragleave", function (event) {
            if (!column.contains(event.relatedTarget)) {
                column.classList.remove("is-drop-target");
            }
        });

        column.addEventListener("drop", function (event) {
            event.preventDefault();
            clearDropTargets();

            if (!dragged) {
                return;
            }

            if (!dragged.dataset.boardId) {
                setStatus(dragged, column.dataset.kanbanColumn);
                return;
            }

            /* Etapas: só para a próxima etapa desta tarefa (conclui a
               atual, mesmo que ela pule colunas) ou, de uma aprovação,
               para a etapa de trabalho anterior (devolve). */
            const from = dragged.closest(".kanban-column");
            const targets = stageTargets(dragged);

            if (column === from) {
                return;
            }

            if (column === targets.next) {
                stageAction(dragged, "advance");
            } else if (targets.back && column === targets.back) {
                stageAction(dragged, "return");
            } else if (dragged.dataset.nextStageName) {
                showError(
                    "A próxima etapa de \"" + dragged.dataset.title + "\" é " +
                    dragged.dataset.nextStageName + ". Arraste para essa coluna " +
                    "ou use o botão Avançar etapa no cartão."
                );
            } else {
                showError("Esta tarefa já está na última etapa.");
            }
        });

    });


    /* --------------------------------------------------------
       VISUALIZAÇÃO: Lista, Kanban ou Calendário
       Lembrada neste navegador; ?visao=kanban (ou calendario) abre
       direto nela. As arquivadas só têm a lista.
       -------------------------------------------------------- */

    const viewButtons = document.querySelectorAll("[data-view]");
    const VIEWS = ["list", "kanban", "calendar"];

    function setView(view, remember) {

        if (isArchivedView || VIEWS.indexOf(view) === -1) {
            view = "list";
        }

        page.dataset.view = view;
        listView.hidden = view !== "list";
        board.hidden = view !== "kanban";

        if (calendar) {
            calendar.hidden = view !== "calendar";
        }

        page.dispatchEvent(new CustomEvent("tasks:view", {
            detail: { view: view }
        }));

        syncViewButtons();

        writeUrlState();

        if (remember) {
            try {
                localStorage.setItem(VIEW_KEY, page.dataset.view);
            } catch (error) {
                /* Sem armazenamento (aba anônima): só não lembra. */
            }
        }

    }

    viewButtons.forEach(function (button) {
        button.addEventListener("click", function () {
            /* Aba de um board: o Kanban passa a mostrar esse board (e o
               filtro de board acompanha, para a lista e o calendário). */
            if (button.dataset.viewBoard && boardFilter) {
                boardFilter.value = button.dataset.viewBoard;
                applyFilters();
            }

            setView(button.dataset.view, true);
        });
    });

    function initialView() {
        const fromUrl = new URLSearchParams(window.location.search).get("visao");
        const urlViews = { lista: "list", kanban: "kanban", calendario: "calendar" };

        if (urlViews[fromUrl]) {
            return urlViews[fromUrl];
        }

        try {
            return localStorage.getItem(VIEW_KEY) || "list";
        } catch (error) {
            return "list";
        }
    }

    /* --------------------------------------------------------
       NOVA TAREFA: atalhos de estimativa
       -------------------------------------------------------- */

    document
        .querySelectorAll("[data-estimate-group]")
        .forEach(function (group) {

            const input = group.querySelector("input");

            group
                .querySelectorAll("[data-estimate-value]")
                .forEach(function (button) {
                    button.addEventListener("click", function () {
                        input.value = button.dataset.estimateValue;
                        input.focus();
                    });
                });

        });


    readUrlState();
    applyFilters();
    setView(initialView(), false);

    /* Daqui em diante cada mudança vai para a URL (e o aviso da ação
       anterior sai dela, para não voltar ao recarregar). */
    urlStateReady = true;
    writeUrlState();

});
