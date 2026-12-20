/*
 * Renovar o vencimento (lista, Kanban e tela da tarefa): abre a janela
 * com a nova data e o motivo. Concluir uma "Cobrança ao cliente" pergunta
 * antes se o cliente já resolveu.
 */
(function () {
    "use strict";

    const dialog = document.getElementById("taskRenewDialog");
    const form = document.getElementById("taskRenewForm");

    function pad(n) { return String(n).padStart(2, "0"); }
    function isoDay(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }

    function nextBusinessDay(from) {
        const d = new Date(from.getTime());
        do { d.setDate(d.getDate() + 1); } while (d.getDay() === 0 || d.getDay() === 6);
        return d;
    }

    function openRenew(source) {
        if (!dialog || !form) return;
        const id = source.dataset.taskId;
        const due = source.dataset.dueIso ? new Date(source.dataset.dueIso) : null;
        const today = new Date();
        const base = due && due > today ? due : today;

        form.action = "/tarefas/" + id + "/renovar";
        form.elements.next.value = window.location.pathname + window.location.search;
        form.elements.due_date.min = isoDay(today);
        form.elements.due_date.value = isoDay(nextBusinessDay(base));
        form.elements.reason.value = "";

        dialog.querySelector("[data-renew-title]").textContent = source.dataset.title || "";
        dialog.querySelector("[data-renew-current]").textContent = due
            ? "Vencimento atual: " + due.toLocaleDateString("pt-BR") + " às " +
              due.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })
            : "";
        dialog.querySelector("[data-renew-hint]").textContent = source.dataset.clientFollowup === "1"
            ? "Cobrança ao cliente: renova na hora, sem aprovação."
            : "O vencimento original continua registrado na tarefa. Se você tem supervisor, a renovação vai para a aprovação dele.";

        if (typeof dialog.showModal === "function") dialog.showModal();
        else dialog.setAttribute("open", "");
        form.elements.reason.focus();
    }

    document.addEventListener("click", function (event) {
        const button = event.target.closest("[data-renew]");
        if (!button) return;
        const source = button.closest("[data-task-id]");
        if (!source) return;
        event.preventDefault();
        openRenew(source);
    });

    if (dialog) {
        dialog.querySelector("[data-renew-cancel]").addEventListener("click", function () {
            dialog.close();
        });
    }

    /* Tela da tarefa: concluir uma cobrança ao cliente pergunta antes. */
    const editForm = document.querySelector("form[data-task-edit-form]");
    if (editForm) {
        const status = editForm.querySelector("select[name=status]");
        const followup = editForm.querySelector("input[name=client_followup]");
        const initial = status ? status.value : "";
        editForm.addEventListener("submit", function (event) {
            if (!status || !followup || !followup.checked) return;
            if (status.value !== "completed" || initial === "completed") return;
            if (!window.confirm(
                "Esta tarefa é uma cobrança ao cliente. O cliente já resolveu?\n\n" +
                "OK conclui a tarefa. Cancelar mantém aberta (use Renovar para um novo vencimento)."
            )) {
                event.preventDefault();
            }
        });
    }

    window.taskRenewConfirmComplete = function (item) {
        if (!item || item.dataset.clientFollowup !== "1") return true;
        return window.confirm(
            "Esta tarefa é uma cobrança ao cliente. O cliente já resolveu?\n\n" +
            "OK conclui a tarefa. Cancelar mantém aberta (use Renovar para um novo vencimento)."
        );
    };
})();
