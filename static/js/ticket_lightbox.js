/* ============================================================
   TICKETS: imagem ampliada
   Clicar numa miniatura abre a imagem grande num modal do Bootstrap,
   com anterior/próxima (botões e setas do teclado). Sem JavaScript, o
   link abre o arquivo numa aba nova.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const modalElement = document.getElementById("ticketLightbox");
    const links = Array.prototype.slice.call(
        document.querySelectorAll("[data-lightbox]")
    );

    if (!modalElement || !links.length || !window.bootstrap) {
        return;
    }

    const modal = window.bootstrap.Modal.getOrCreateInstance(modalElement);
    const image = modalElement.querySelector("[data-lightbox-image]");
    const title = modalElement.querySelector("[data-lightbox-title]");
    const count = modalElement.querySelector("[data-lightbox-count]");
    const openLink = modalElement.querySelector("[data-lightbox-open]");
    const prev = modalElement.querySelector("[data-lightbox-prev]");
    const next = modalElement.querySelector("[data-lightbox-next]");

    let current = 0;

    function show(index) {
        current = (index + links.length) % links.length;

        const link = links[current];

        image.src = link.getAttribute("href");
        image.alt = link.dataset.name || "";
        title.textContent = link.dataset.name || "Imagem";
        openLink.href = link.getAttribute("href");
        count.textContent = links.length > 1
            ? (current + 1) + " de " + links.length
            : "";

        prev.hidden = next.hidden = links.length < 2;
    }

    links.forEach(function (link, index) {
        link.addEventListener("click", function (event) {
            /* Ctrl/Cmd+clique continua abrindo numa aba nova. */
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) {
                return;
            }

            event.preventDefault();
            show(index);
            modal.show();
        });
    });

    prev.addEventListener("click", function () { show(current - 1); });
    next.addEventListener("click", function () { show(current + 1); });

    /* No documento: logo ao abrir, o foco ainda pode estar na miniatura. */
    document.addEventListener("keydown", function (event) {
        if (!modalElement.classList.contains("show")) {
            return;
        }

        if (event.key === "ArrowLeft") {
            show(current - 1);
        } else if (event.key === "ArrowRight") {
            show(current + 1);
        }
    });

    modalElement.addEventListener("hidden.bs.modal", function () {
        image.removeAttribute("src");
    });

});
