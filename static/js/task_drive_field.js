/* ============================================================
   TAREFAS: pasta do Drive
   Tarefa de criativo pede o link da pasta do Google Drive onde o
   arquivo vai ficar (obrigatório). Nos outros tipos o campo some,
   a não ser que a tarefa já tenha um link.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {
    const REQUIRED_TYPES = ["creative"];

    document.querySelectorAll("[data-drive-field]").forEach(function (field) {
        const form = field.closest("form");
        const type = form && form.querySelector('[name="task_type"]');
        const input = field.querySelector('[name="drive_url"]');
        const star = field.querySelector("[data-drive-required]");

        if (!type || !input) {
            return;
        }

        function update() {
            const required = REQUIRED_TYPES.indexOf(type.value) !== -1;
            field.hidden = !required && !input.value;
            input.required = required;
            if (star) {
                star.hidden = !required;
            }
        }

        type.addEventListener("change", update);
        input.addEventListener("input", update);
        update();

        /* O modal de nova tarefa é limpo ao abrir de novo. */
        const modal = field.closest(".modal");
        if (modal) {
            modal.addEventListener("show.bs.modal", function () {
                setTimeout(update, 0);
            });
        }
    });
});
