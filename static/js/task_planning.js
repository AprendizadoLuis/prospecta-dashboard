/* ============================================================
   TAREFAS: campo de planejamento semanal
   O motivo só aparece (e só é enviado) quando a tarefa surgiu
   durante a semana. "Outro motivo" exige a observação.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    document
        .querySelectorAll("[data-planning-group]")
        .forEach(function (group) {

            const radios = group.querySelectorAll('input[name="planning"]');
            const fields = group.querySelector("[data-unplanned-fields]");
            const reason = fields.querySelector('[name="unplanned_reason"]');
            const note = fields.querySelector('[name="unplanned_note"]');

            function sync() {
                const checked = group.querySelector(
                    'input[name="planning"]:checked'
                );
                const unplanned = Boolean(checked) &&
                    checked.value === "unplanned";

                /* Campo escondido fica desabilitado: o navegador não
                   cobra o "obrigatório" de algo que a pessoa não vê. */
                fields.hidden = !unplanned;
                reason.disabled = !unplanned;
                note.disabled = !unplanned;
                note.required = unplanned && reason.value === "other";
            }

            radios.forEach(function (radio) {
                radio.addEventListener("change", sync);
            });

            reason.addEventListener("change", sync);

            /* O modal de nova tarefa é limpo com form.reset(). */
            const form = group.closest("form");

            if (form) {
                form.addEventListener("reset", function () {
                    setTimeout(sync, 0);
                });
            }

            sync();

        });

});
