/* ============================================================
   TAREFAS: timer (ticket #9)
   Botão ▶/⏸ na lista e no cartão do Kanban: inicia ou pausa o timer
   de quem está logado, sem recarregar. Cada pessoa tem um timer só:
   iniciar outro pausa o anterior (o servidor devolve quais pausou).
   Os totais que estão rodando andam a cada 30 s, na lista e na tela
   da tarefa (painel "Tempo").
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    function format(seconds) {
        seconds = Math.max(0, Math.floor(seconds));
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.floor((seconds % 3600) / 60);

        if (hours) {
            return hours + "h " + String(minutes).padStart(2, "0") + "min";
        }

        return minutes + "min";
    }

    const loadedAt = Date.now();

    /* Todos os totais da página: botões e o painel da tarefa. */
    function counters() {
        return document.querySelectorAll("[data-timer-button], [data-timer-total]");
    }

    function labelOf(element) {
        return element.matches("[data-timer-total]")
            ? element
            : element.querySelector("[data-timer-label]");
    }

    function tick() {
        const elapsed = (Date.now() - loadedAt) / 1000;

        counters().forEach(function (element) {
            if (element.dataset.timerRunning !== "1") {
                return;
            }

            const base = Number(element.dataset.timerBase || element.dataset.timerSeconds || 0);
            const since = Number(element.dataset.timerSince || 0);

            labelOf(element).textContent = format(
                base + (since ? (Date.now() - since) / 1000 : elapsed)
            );
        });
    }

    function setButton(button, running, seconds) {
        button.dataset.timerRunning = running ? "1" : "";
        button.dataset.timerBase = String(seconds);
        button.dataset.timerSince = running ? String(Date.now()) : "";
        button.classList.toggle("is-running", running);

        const icon = button.querySelector("[data-timer-icon]");
        icon.classList.toggle("bi-pause-fill", running);
        icon.classList.toggle("bi-play-fill", !running);
        button.title = running ? "Pausar o timer" : "Iniciar o timer";
        labelOf(button).textContent = format(seconds);
    }

    /* Mesma tarefa aparece na lista e no Kanban: atualiza as duas. */
    function buttonsOf(taskId) {
        return document.querySelectorAll(
            '[data-task-id="' + taskId + '"] [data-timer-button]'
        );
    }

    document.addEventListener("click", function (event) {
        const button = event.target.closest("[data-timer-button]");

        if (!button || button.disabled) {
            return;
        }

        event.preventDefault();
        event.stopPropagation();

        const item = button.closest("[data-task-id]");
        const running = button.dataset.timerRunning === "1";
        const body = new FormData();
        body.append("action", running ? "stop" : "start");
        button.disabled = true;

        fetch(button.dataset.timerUrl, {
            method: "POST",
            body: body,
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" }
        })
            .then(function (response) {
                return response.json().then(function (result) {
                    if (!response.ok || !result.ok) {
                        throw new Error(result.error || "Não foi possível mudar o timer.");
                    }
                    return result;
                });
            })
            .then(function (result) {
                (item ? buttonsOf(item.dataset.taskId) : [button]).forEach(function (other) {
                    setButton(other, result.running, result.tracked_seconds);
                });

                /* O timer que estava rodando em outra tarefa parou. */
                (result.paused_task_ids || []).forEach(function (taskId) {
                    buttonsOf(taskId).forEach(function (other) {
                        const seconds = Number(other.dataset.timerBase || other.dataset.timerSeconds || 0) +
                            (other.dataset.timerSince
                                ? (Date.now() - Number(other.dataset.timerSince)) / 1000
                                : (Date.now() - loadedAt) / 1000);
                        setButton(other, false, Math.floor(seconds));
                    });
                });
            })
            .catch(function (error) {
                window.alert(error.message);
            })
            .finally(function () {
                button.disabled = false;
            });
    });

    window.setInterval(tick, 30000);

});
