/* ============================================================
   CONFIGURAÇÕES: editor de etapas de um template
   Adicionar, tirar e reordenar etapas (a final fica sempre no fim);
   "Responsável padrão" mostra o campo de pessoa ou de produto
   quando é preciso; "Opcional" vira o campo escondido da linha.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const form = document.querySelector("[data-template-form]");

    if (!form) {
        return;
    }

    const list = form.querySelector("[data-stage-rows]");
    const blank = form.querySelector("[data-new-stage]");
    const addButton = form.querySelector("[data-add-stage]");
    const MAX = Number(form.dataset.maxStages) || 15;

    function rows() {
        return Array.prototype.slice.call(list.querySelectorAll("[data-stage-row]"));
    }

    function finalRow() {
        return list.querySelector(".is-final");
    }

    function syncRow(row) {
        const kind = row.querySelector("[data-default-kind]");

        if (kind) {
            row.querySelectorAll("[data-default-for]").forEach(function (field) {
                const show = field.dataset.defaultFor === kind.value;
                field.hidden = !show;
                field.querySelector("select").required = show;
            });
        }

        const optional = row.querySelector("[data-optional-box]");

        if (optional) {
            optional.closest("label").querySelector('input[type="hidden"]').value =
                optional.checked ? "1" : "0";
        }
    }

    function syncAll() {
        const all = rows();

        all.forEach(function (row, index) {
            syncRow(row);

            const up = row.querySelector('[data-move="up"]');
            const down = row.querySelector('[data-move="down"]');
            const remove = row.querySelector("[data-remove]");
            const working = all.filter(function (item) { return !item.classList.contains("is-final"); });

            if (up) { up.disabled = index === 0; }
            if (down) { down.disabled = index >= working.length - 1; }
            if (remove) { remove.disabled = working.length <= 1; }
        });

        addButton.disabled = all.length >= MAX;
    }

    list.addEventListener("change", function (event) {
        const row = event.target.closest("[data-stage-row]");
        if (row) {
            syncRow(row);
        }
    });

    list.addEventListener("click", function (event) {
        const button = event.target.closest("button");
        const row = button && button.closest("[data-stage-row]");

        if (!row) {
            return;
        }

        if (button.dataset.move === "up" && row.previousElementSibling) {
            list.insertBefore(row, row.previousElementSibling);
        } else if (button.dataset.move === "down") {
            const next = row.nextElementSibling;
            if (next && !next.classList.contains("is-final")) {
                list.insertBefore(next, row);
            }
        } else if (button.hasAttribute("data-remove")) {
            row.remove();
        }

        syncAll();
    });

    addButton.addEventListener("click", function () {
        const row = blank.content.firstElementChild.cloneNode(true);
        list.insertBefore(row, finalRow());
        syncAll();
        row.querySelector('[name="stage_name"]').focus();
    });

    syncAll();

});
