/* ============================================================
   CONFIGURAÇÕES > MODELOS DE TAREFA: editor do modelo
   Uma ficha por tarefa do modelo: título, D+n, board, tipo,
   prioridade, estimativa, descrição, checklist e as etapas do board
   (incluir, responsável padrão e dias úteis). Ao salvar, tudo vai
   em JSON no campo items_json (routes/task_models.py valida).
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const form = document.querySelector("[data-model-form]");
    const source = document.getElementById("modelEditorData");

    if (!form || !source) {
        return;
    }

    const data = JSON.parse(source.textContent);
    const list = form.querySelector("[data-model-items]");
    const output = form.querySelector("[data-items-json]");
    const boards = data.boards || [];

    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) {
            node.className = className;
        }
        if (text !== undefined) {
            node.textContent = text;
        }
        return node;
    }

    function field(label, control, className) {
        const wrap = el("label", "flows-field " + (className || ""));
        wrap.appendChild(el("span", "", label));
        wrap.appendChild(control);
        return wrap;
    }

    function select(options, value, className) {
        const node = el("select", className || "form-select form-select-sm");
        options.forEach(function (option) {
            const item = el("option", "", option[1]);
            item.value = option[0];
            node.appendChild(item);
        });
        node.value = value == null ? "" : String(value);
        return node;
    }

    function input(type, value, attrs) {
        const node = el("input", "form-control form-control-sm");
        node.type = type;
        node.value = value == null ? "" : value;
        Object.keys(attrs || {}).forEach(function (key) {
            node.setAttribute(key, attrs[key]);
        });
        return node;
    }

    function boardById(id) {
        return boards.find(function (board) { return board.id === id; }) || boards[0];
    }

    const userOptions = [["", "Escolha…"]].concat(
        (data.users || []).map(function (user) { return [user.id, user.name]; })
    );
    const productOptions = [["", "Escolha…"]].concat(
        (data.products || []).map(function (product) { return [product.id, product.name]; })
    );
    const kindOptions = [["", "Escolhido ao usar o modelo"]].concat(
        Object.keys(data.default_kinds || {}).map(function (key) {
            return [key, data.default_kinds[key]];
        })
    );

    /* Etapas do board para a ficha: as escolhidas (ou os padrões). */
    function stageRows(item, board, container) {
        container.replaceChildren();

        const chosen = {};
        (item.stages || []).forEach(function (stage) {
            chosen[stage.board_stage_id] = stage;
        });
        const fresh = !item.stages;
        const working = board.stages.filter(function (stage) { return stage.kind !== "final"; });

        working.forEach(function (stage, index) {
            const config = chosen[stage.id] || {
                default_kind: stage.default_kind,
                default_user_id: stage.default_user_id,
                default_product_id: stage.default_product_id,
                days: stage.default_days
            };
            const included = index === 0 || (fresh ? !stage.optional : Boolean(chosen[stage.id]));
            const row = el("li", "model-stage");
            row.dataset.stageId = stage.id;

            const check = el("label", "flows-check model-stage-include");
            const box = el("input");
            box.type = "checkbox";
            box.checked = included;
            box.disabled = index === 0;
            box.setAttribute("data-stage-include", "");
            check.appendChild(box);
            check.appendChild(document.createTextNode(" " + stage.name));
            if (stage.kind === "approval") {
                check.appendChild(el("span", "stage-kind stage-kind-approval", "Aprovação"));
            }
            row.appendChild(check);

            const kind = select(kindOptions, config.default_kind);
            kind.setAttribute("data-stage-kind", "");
            const user = select(userOptions, config.default_user_id);
            user.setAttribute("data-stage-user", "");
            const product = select(productOptions, config.default_product_id);
            product.setAttribute("data-stage-product", "");
            const days = input("number", config.days, { min: "0", max: "365" });
            days.setAttribute("data-stage-days", "");

            const userField = field("Pessoa", user);
            const productField = field("Produto", product);

            function syncKind() {
                userField.hidden = kind.value !== "user";
                productField.hidden = kind.value !== "client_product";
            }

            function syncIncluded() {
                row.classList.toggle("is-skipped", !box.checked);
                [kind, user, product, days].forEach(function (control) {
                    control.disabled = !box.checked;
                });
            }

            kind.addEventListener("change", syncKind);
            box.addEventListener("change", syncIncluded);

            row.appendChild(field("Responsável padrão", kind));
            row.appendChild(userField);
            row.appendChild(productField);
            row.appendChild(field("Dias úteis", days, "model-stage-days"));

            container.appendChild(row);
            syncKind();
            syncIncluded();
        });

        const final = board.stages.find(function (stage) { return stage.kind === "final"; });
        if (final) {
            const end = el("li", "model-stage is-final", "Fim: " + final.name);
            container.appendChild(end);
        }
    }

    function renumber() {
        Array.prototype.forEach.call(list.children, function (card, index) {
            card.querySelector("[data-item-number]").textContent = "Tarefa " + (index + 1);
        });
    }

    function addItem(item) {
        item = item || {
            title: "", offset_days: 1, board_id: boards[0] ? boards[0].id : "",
            task_type: "onboarding", priority: "medium", estimated_hours: "1",
            description: "", checklist: ""
        };

        const card = el("li", "model-item");

        const head = el("div", "model-item-head");
        head.appendChild(el("strong", "", ""));
        head.firstChild.setAttribute("data-item-number", "");

        const actions = el("div", "flows-row-actions");
        [["up", "bi-arrow-up", "Subir tarefa"], ["down", "bi-arrow-down", "Descer tarefa"], ["remove", "bi-trash", "Tirar tarefa"]].forEach(function (spec) {
            const button = el("button", "btn btn-light btn-sm" + (spec[0] === "remove" ? " text-danger" : ""));
            button.type = "button";
            button.setAttribute("aria-label", spec[2]);
            button.dataset.action = spec[0];
            button.appendChild(el("i", "bi " + spec[1]));
            actions.appendChild(button);
        });
        head.appendChild(actions);
        card.appendChild(head);

        const grid = el("div", "model-item-grid");
        const title = input("text", item.title, { maxlength: "255", placeholder: "Ex.: Reunião de kickoff" });
        title.setAttribute("data-item-title", "");
        grid.appendChild(field("Título", title, "model-item-title"));

        const offset = input("number", item.offset_days, { min: "0", max: "365" });
        offset.setAttribute("data-item-offset", "");
        grid.appendChild(field("Prazo (D+ dias úteis)", offset));

        const board = select(boards.map(function (b) { return [b.id, b.name]; }), item.board_id);
        board.setAttribute("data-item-board", "");
        grid.appendChild(field("Board", board));

        const type = select(Object.keys(data.task_types).map(function (k) { return [k, data.task_types[k]]; }), item.task_type);
        type.setAttribute("data-item-type", "");
        grid.appendChild(field("Tipo", type));

        const priority = select(Object.keys(data.priorities).map(function (k) { return [k, data.priorities[k]]; }), item.priority);
        priority.setAttribute("data-item-priority", "");
        grid.appendChild(field("Prioridade", priority));

        const hours = input("number", item.estimated_hours, { min: "0.25", max: "999", step: "0.25" });
        hours.setAttribute("data-item-hours", "");
        grid.appendChild(field("Estimativa (horas)", hours));
        card.appendChild(grid);

        const texts = el("div", "model-item-texts");
        const description = el("textarea", "form-control form-control-sm");
        description.rows = 3;
        description.value = item.description || "";
        description.setAttribute("data-item-description", "");
        texts.appendChild(field("Descrição", description));

        const checklist = el("textarea", "form-control form-control-sm");
        checklist.rows = 3;
        checklist.value = item.checklist || "";
        checklist.placeholder = "Um item por linha";
        checklist.setAttribute("data-item-checklist", "");
        texts.appendChild(field("Checklist (um por linha, até " + data.max_checklist + ")", checklist));
        card.appendChild(texts);

        const stagesBox = el("div", "model-item-stages");
        stagesBox.appendChild(el("span", "model-item-stages-label", "Etapas"));
        const stages = el("ol", "model-stages");
        stagesBox.appendChild(stages);
        stagesBox.appendChild(el("p", "form-text", "A última etapa marcada termina no dia D+n; as anteriores vêm antes, com estes intervalos. A primeira etapa sempre fica."));
        card.appendChild(stagesBox);

        stageRows(item, boardById(board.value), stages);

        board.addEventListener("change", function () {
            stageRows({}, boardById(board.value), stages);
        });

        list.appendChild(card);
        renumber();
        return card;
    }

    list.addEventListener("click", function (event) {
        const button = event.target.closest("[data-action]");
        if (!button) {
            return;
        }
        const card = button.closest(".model-item");

        if (button.dataset.action === "remove") {
            card.remove();
        } else if (button.dataset.action === "up" && card.previousElementSibling) {
            list.insertBefore(card, card.previousElementSibling);
        } else if (button.dataset.action === "down" && card.nextElementSibling) {
            list.insertBefore(card.nextElementSibling, card);
        }
        renumber();
    });

    form.querySelector("[data-add-item]").addEventListener("click", function () {
        if (list.children.length >= data.max_items) {
            window.alert("O modelo pode ter até " + data.max_items + " tarefas.");
            return;
        }
        addItem().querySelector("[data-item-title]").focus();
    });

    function serialize() {
        return Array.prototype.map.call(list.children, function (card) {
            const q = function (selector) { return card.querySelector(selector); };

            return {
                title: q("[data-item-title]").value,
                offset_days: q("[data-item-offset]").value,
                board_id: q("[data-item-board]").value,
                task_type: q("[data-item-type]").value,
                priority: q("[data-item-priority]").value,
                estimated_hours: q("[data-item-hours]").value,
                description: q("[data-item-description]").value,
                checklist: q("[data-item-checklist]").value,
                stages: Array.prototype.filter.call(
                    card.querySelectorAll(".model-stage[data-stage-id]"),
                    function (row) { return row.querySelector("[data-stage-include]").checked; }
                ).map(function (row) {
                    return {
                        board_stage_id: row.dataset.stageId,
                        default_kind: row.querySelector("[data-stage-kind]").value,
                        default_user_id: row.querySelector("[data-stage-user]").value,
                        default_product_id: row.querySelector("[data-stage-product]").value,
                        days: row.querySelector("[data-stage-days]").value
                    };
                })
            };
        });
    }

    form.addEventListener("submit", function () {
        output.value = JSON.stringify(serialize());
    });

    (data.items || []).forEach(function (item) {
        addItem(item);
    });

    if (!list.children.length) {
        addItem();
    }
});
