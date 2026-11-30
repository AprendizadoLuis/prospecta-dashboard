/* ============================================================
   TAREFAS: campo "Precisa de aprovação"
   O aprovador só aparece (e só é enviado) com a caixa marcada.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    document.querySelectorAll("[data-approval-group]").forEach(function (group) {

        const toggle = group.querySelector("[data-approval-toggle]");
        const approver = group.querySelector("[data-approval-approver]");

        if (!toggle || !approver) {
            return;
        }

        const select = approver.querySelector("select");

        function sync() {
            approver.hidden = !toggle.checked;
            select.disabled = !toggle.checked;
        }

        toggle.addEventListener("change", sync);

        const form = group.closest("form");

        if (form) {
            form.addEventListener("reset", function () {
                setTimeout(sync, 0);
            });
        }

        sync();

    });

});
