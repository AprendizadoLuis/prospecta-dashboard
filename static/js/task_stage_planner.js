/* ============================================================
   TAREFAS: planejador de etapas da "Nova tarefa"
   Para o board escolhido, uma linha por etapa: incluir (a primeira
   e o fim sempre ficam), responsável e data de entrega. A sugestão
   (responsável padrão e datas) vem do servidor (/api/tarefas/plano,
   services/flow_service.py); ao incluir ou tirar etapas, ou mudar o
   início, as datas são refeitas em dias úteis (seg a sex).
   O produto escolhe o board (até a pessoa trocar o board à mão).
   O campo escondido due_date leva a data da última etapa (usada
   pelo "Repetir").
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    function readJson(id, fallback) {
        const node = document.getElementById(id);

        try {
            return node ? JSON.parse(node.textContent) : fallback;
        } catch (error) {
            return fallback;
        }
    }

    const boards = readJson("flowBoards", []);
    const users = readJson("flowUsers", []);

    /* Datas como "AAAA-MM-DD", no calendário local. */
    function iso(date) {
        return date.getFullYear() + "-" +
            String(date.getMonth() + 1).padStart(2, "0") + "-" +
            String(date.getDate()).padStart(2, "0");
    }

    function parse(value) {
        const parts = (value || "").split("-").map(Number);
        return parts.length === 3 ? new Date(parts[0], parts[1] - 1, parts[2]) : null;
    }

    function isBusiness(date) {
        return date.getDay() !== 0 && date.getDay() !== 6;
    }

    function onOrAfter(date) {
        const day = new Date(date);
        while (!isBusiness(day)) {
            day.setDate(day.getDate() + 1);
        }
        return day;
    }

    /* O mesmo cálculo de flow_service.forward_dates. */
    function addBusiness(date, count) {
        let day = onOrAfter(date);
        for (let i = 0; i < count; i += 1) {
            day.setDate(day.getDate() + 1);
            day = onOrAfter(day);
        }
        return day;
    }

    document.querySelectorAll("[data-stage-planner]").forEach(function (planner) {

        const form = planner.closest("form");
        const list = planner.querySelector("[data-planner-list]");
        const start = planner.querySelector("[data-planner-start]");
        const errorBox = planner.querySelector("[data-planner-error]");
        const boardSelect = form.querySelector("[data-planner-board]");
        const client = form.querySelector('[name="client_id"]');
        const product = form.querySelector('[name="product_id"]');
        const due = form.querySelector("[data-planner-due]");
        const modal = planner.closest(".modal");

        let boardChosenByHand = false;
        let request = 0;
        /* Tarefa de tráfego: dia de otimização do cliente (0 = segunda). */
        let optimizationWeekday = null;

        function board() {
            return boards.find(function (item) {
                return item.id === boardSelect.value;
            });
        }

        function setError(message) {
            errorBox.textContent = message || "";
            errorBox.hidden = !message;
        }

        function rows() {
            return Array.prototype.slice.call(list.querySelectorAll("[data-plan-stage]"));
        }

        /* Tarefa de tráfego: a última etapa vai para o próximo dia de
           otimização do cliente (a partir da data calculada). */
        function toOptimizationDay() {
            const hint = planner.querySelector("[data-planner-optimization]");
            const work = rows().filter(function (row) {
                return row.dataset.include === "1" && row.dataset.kind !== "final";
            });
            const last = work[work.length - 1];

            if (hint) {
                hint.hidden = optimizationWeekday === null || !last;
            }
            if (optimizationWeekday === null || !last) {
                return;
            }

            const input = last.querySelector("[data-stage-date]");
            const day = parse(input.value) || new Date();
            /* getDay: 0 = domingo; o cadastro usa 0 = segunda. */
            const target = (optimizationWeekday + 1) % 7;
            while (day.getDay() !== target) {
                day.setDate(day.getDate() + 1);
            }
            input.value = iso(day);
        }

        /* Data da última etapa incluída -> due_date (e o resumo do Repetir). */
        function syncDue() {
            const dates = rows()
                .filter(function (row) { return row.dataset.include === "1" && row.dataset.kind !== "final"; })
                .map(function (row) { return row.querySelector("[data-stage-date]").value; })
                .filter(Boolean);

            due.value = dates.length ? dates[dates.length - 1] + "T18:00" : "";
            due.dispatchEvent(new Event("input", { bubbles: true }));
        }

        /* Refaz as datas das etapas incluídas a partir do início. */
        function recompute() {
            let current = onOrAfter(parse(start.value) || new Date());

            rows().forEach(function (row) {
                const input = row.querySelector("[data-stage-date]");

                if (!input || row.dataset.include !== "1") {
                    return;
                }

                current = addBusiness(current, Number(row.dataset.days) || 0);
                input.value = iso(current);
            });

            toOptimizationDay();
            syncDue();
        }

        function userSelect(stage) {
            const select = document.createElement("select");
            select.className = "form-select form-select-sm";
            select.name = "stage_" + stage.board_stage_id + "_responsible";
            select.setAttribute("aria-label", "Responsável pela etapa " + stage.name);

            const empty = document.createElement("option");
            empty.value = "";
            empty.textContent = "Escolha o responsável…";
            select.appendChild(empty);

            users.forEach(function (user) {
                const option = document.createElement("option");
                option.value = user.id;
                option.textContent = user.name;
                select.appendChild(option);
            });

            select.value = stage.responsible_id || "";
            return select;
        }

        function setIncluded(row, included) {
            row.dataset.include = included ? "1" : "";
            row.classList.toggle("is-skipped", !included);

            /* Sem "required" nativo: o aviso do envio (abaixo) diz qual
               etapa falta, em vez do balão genérico do navegador. */
            row.querySelectorAll("select, [data-stage-date]").forEach(function (field) {
                field.disabled = !included;
            });
        }

        function render(plan) {
            list.replaceChildren();

            plan.forEach(function (stage, index) {
                const li = document.createElement("li");
                const final = stage.kind === "final";
                const locked = final || index === 0;

                li.className = "stage-plan-row" + (final ? " is-final" : "");
                li.dataset.planStage = stage.board_stage_id;
                li.dataset.kind = stage.kind;
                li.dataset.days = stage.default_days || 0;

                /* Incluir: a primeira e o fim não saem. */
                const check = document.createElement("label");
                check.className = "stage-plan-include";
                const box = document.createElement("input");
                box.type = "checkbox";
                box.checked = stage.include;
                box.disabled = locked;
                box.setAttribute("aria-label", "Incluir a etapa " + stage.name);
                check.appendChild(box);
                li.appendChild(check);

                if (!final) {
                    const hidden = document.createElement("input");
                    hidden.type = "hidden";
                    hidden.name = "stage_" + stage.board_stage_id + "_include";
                    hidden.value = stage.include ? "1" : "";
                    li.appendChild(hidden);

                    box.addEventListener("change", function () {
                        hidden.value = box.checked ? "1" : "";
                        setIncluded(li, box.checked);
                        recompute();
                    });
                }

                const name = document.createElement("span");
                name.className = "stage-plan-name";
                name.textContent = stage.name;

                if (stage.kind === "approval") {
                    const tag = document.createElement("span");
                    tag.className = "stage-kind stage-kind-approval";
                    tag.textContent = "Aprovação";
                    name.appendChild(tag);
                } else if (final) {
                    const tag = document.createElement("span");
                    tag.className = "stage-kind stage-kind-final";
                    tag.textContent = "Fim";
                    name.appendChild(tag);
                }

                li.appendChild(name);

                if (!final) {
                    li.appendChild(userSelect(stage));

                    const date = document.createElement("input");
                    date.type = "date";
                    date.className = "form-control form-control-sm";
                    date.name = "stage_" + stage.board_stage_id + "_date";
                    date.value = stage.planned_date || "";
                    date.setAttribute("data-stage-date", "");
                    date.setAttribute("aria-label", "Data de entrega da etapa " + stage.name);
                    date.addEventListener("change", syncDue);
                    li.appendChild(date);
                }

                list.appendChild(li);

                if (!final) {
                    setIncluded(li, stage.include);
                }
            });

            toOptimizationDay();
            syncDue();
        }

        /* Sugestão do servidor (responsáveis padrão do cliente). */
        function load() {
            const current = board();

            if (!current) {
                list.replaceChildren();
                return;
            }

            const ticket = ++request;
            const params = new URLSearchParams({
                board: current.id,
                cliente: client ? client.value : "",
                produto: product ? product.value : "",
                inicio: start.value
            });

            setError("");

            fetch(planner.dataset.planUrl + "?" + params.toString(), {
                headers: { "X-Requested-With": "fetch" },
                credentials: "same-origin"
            })
                .then(function (response) { return response.json(); })
                .then(function (result) {
                    if (ticket !== request) {
                        return;
                    }

                    if (!result.ok) {
                        throw new Error(result.error);
                    }

                    optimizationWeekday = typeof result.optimization_weekday === "number"
                        ? result.optimization_weekday
                        : null;
                    render(result.plan);
                })
                .catch(function () {
                    if (ticket === request) {
                        setError("Não foi possível carregar as etapas do board. Recarregue a página.");
                    }
                });
        }

        function boardForProduct() {
            const chosen = product ? product.value : "";
            const match = boards.find(function (item) {
                return chosen && item.product_id === chosen;
            }) || boards.find(function (item) { return item.is_default; }) || boards[0];

            if (match && boardSelect.value !== match.id) {
                boardSelect.value = match.id;
                return true;
            }

            return false;
        }

        boardSelect.addEventListener("change", function (event) {
            if (event.isTrusted) {
                boardChosenByHand = true;
            }
            load();
        });

        /* O produto é sugerido ao escolher o cliente (task_product.js,
           que roda antes neste mesmo evento e não avisa a mudança):
           confere o board de novo antes de carregar as etapas. */
        if (client) {
            client.addEventListener("change", function () {
                if (!boardChosenByHand) {
                    boardForProduct();
                }
                load();
            });
        }

        if (product) {
            product.addEventListener("change", function () {
                if (!boardChosenByHand) {
                    boardForProduct();
                }
                /* Recarrega também para saber se é tarefa de tráfego. */
                load();
            });
        }

        start.addEventListener("change", recompute);

        /* Não envia com etapa incluída sem responsável ou data. */
        form.addEventListener("submit", function (event) {
            const missing = rows().find(function (row) {
                if (row.dataset.include !== "1" || row.dataset.kind === "final") {
                    return false;
                }
                return !row.querySelector("select").value ||
                    !row.querySelector("[data-stage-date]").value;
            });

            if (missing) {
                event.preventDefault();
                setError("Escolha o responsável e a data da etapa " +
                    missing.querySelector(".stage-plan-name").firstChild.textContent + ".");
                missing.querySelector("select").focus();
            }
        });

        function reset() {
            boardChosenByHand = false;
            start.value = iso(new Date());
            boardForProduct();
            load();
        }

        if (modal) {
            modal.addEventListener("show.bs.modal", function () {
                /* O cliente do "+ Tarefa" chega depois deste evento. */
                setTimeout(reset, 0);
            });
        } else {
            reset();
        }

        start.value = iso(new Date());
    });

});
