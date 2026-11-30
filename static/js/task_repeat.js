/* ============================================================
   TAREFAS: campo "Repetir" da nova tarefa
   Tarefa recorrente não pergunta o planejamento (as ocorrências
   entram como planejadas) e mostra o resumo da repetição a partir
   do prazo: "Toda segunda-feira, às 18h".
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const WEEKDAYS = [
        "domingo",
        "segunda-feira",
        "terça-feira",
        "quarta-feira",
        "quinta-feira",
        "sexta-feira",
        "sábado"
    ];

    document.querySelectorAll("[data-repeat-group]").forEach(function (group) {

        const form = group.closest("form");
        const select = group.querySelector("[data-repeat-select]");
        const summary = group.querySelector("[data-repeat-summary]");
        const hint = group.querySelector("[data-repeat-hint]");
        const due = form.querySelector('[name="due_date"]');
        const planning = form.querySelector("[data-planning-wrap]");

        /* O mesmo texto de describe_frequency (recurrence_service.py). */
        function describe(frequency, value) {
            if (!frequency || !value) {
                return "";
            }

            const date = new Date(value);

            if (Number.isNaN(date.getTime())) {
                return "";
            }

            const weekend = date.getDay() === 0 || date.getDay() === 6;
            const weekday = WEEKDAYS[date.getDay()];
            const minutes = date.getMinutes();
            const time = " às " + date.getHours() + "h" +
                (minutes ? String(minutes).padStart(2, "0") : "");

            if (frequency === "weekly") {
                return (weekend ? "Todo " : "Toda ") + weekday + "," + time;
            }

            if (frequency === "biweekly") {
                return "A cada 2 semanas, " + (weekend ? "no " : "na ") +
                    weekday + "," + time;
            }

            const day = date.getDate();

            return "Todo dia " + day +
                (day > 28 ? " (ou o último dia do mês)" : "") + "," + time;
        }

        function sync() {
            const repeating = Boolean(select.value);

            summary.textContent = describe(select.value, due.value);
            hint.hidden = !repeating;

            if (!planning) {
                return;
            }

            planning.hidden = repeating;

            /* Escondido fica desabilitado: o navegador não cobra o
               "obrigatório" de um campo que a pessoa não vê. */
            planning.querySelectorAll("input, select").forEach(function (field) {
                field.disabled = repeating;
            });

            /* De volta: o task_planning.js decide o que fica ativo. */
            if (!repeating) {
                const radio = planning.querySelector('input[name="planning"]');

                if (radio) {
                    radio.dispatchEvent(new Event("change"));
                }
            }
        }

        select.addEventListener("change", sync);
        due.addEventListener("input", sync);

        form.addEventListener("reset", function () {
            setTimeout(sync, 0);
        });

        sync();

        /* "Nova recorrente" (aba Recorrentes): abre o modal já com
           "Toda semana" escolhido. */
        const modal = group.closest(".modal");

        if (modal && window.bootstrap &&
            new URLSearchParams(window.location.search).get("nova") === "recorrente") {
            select.value = "weekly";
            sync();
            window.bootstrap.Modal.getOrCreateInstance(modal).show();
        }

    });

});
