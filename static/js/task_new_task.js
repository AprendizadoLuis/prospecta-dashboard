/* ============================================================
   TAREFAS: "Nova tarefa" já preenchida
   Ao abrir o modal:
     - o cliente vem do "+ Tarefa" do grupo em que a pessoa clicou;
     - quem está criando já vem como responsável;
     - o prazo vem para hoje às 18h (depois das 18h, amanhã às 18h).
   Tudo continua editável. Ao fechar, o formulário volta ao início,
   para a próxima tarefa abrir limpa.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const modal = document.getElementById("newTaskModal");

    if (!modal) {
        return;
    }

    const form = modal.querySelector("form");
    const client = form.querySelector('[name="client_id"]');
    const due = form.querySelector('[name="due_date"]');
    const currentUser = modal.dataset.currentUser;

    const DEFAULT_HOUR = 18;

    function pad(number) {
        return String(number).padStart(2, "0");
    }

    function defaultDue() {
        const date = new Date();

        if (date.getHours() >= DEFAULT_HOUR) {
            date.setDate(date.getDate() + 1);
        }

        return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" +
            pad(date.getDate()) + "T" + pad(DEFAULT_HOUR) + ":00";
    }

    modal.addEventListener("show.bs.modal", function (event) {
        const trigger = event.relatedTarget;
        const clientId = trigger && trigger.dataset.newTaskClient;

        if (clientId && client) {
            client.value = clientId;
            client.dispatchEvent(new Event("change", { bubbles: true }));
        }

        const people = form.querySelector("[data-people-editor]");
        const editor = people && people.peopleEditor;

        if (editor && !editor.ids().length && currentUser) {
            editor.add(currentUser);
        }

        if (due && !due.value) {
            due.value = defaultDue();
            due.dispatchEvent(new Event("input", { bubbles: true }));
        }
    });

    modal.addEventListener("shown.bs.modal", function () {
        const title = form.querySelector('[name="title"]');

        if (title) {
            title.focus();
        }
    });

    modal.addEventListener("hidden.bs.modal", function () {
        form.reset();
    });

});
