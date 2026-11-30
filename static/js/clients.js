/* ============================================================
   CLIENTES: filtros dos cards
   Busca, responsável, produto e status, no navegador. Os filtros
   escolhidos são lembrados neste navegador.

   Responsável: o gestor ou o responsável por algum produto. Com um
   produto escolhido junto, a pessoa precisa ser a responsável por
   aquele produto (ex.: Social media + Alex).
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const page = document.getElementById("clientsPage");
    const grid = document.getElementById("clientGrid");

    if (!page || !grid) {
        return;
    }

    const STORAGE_KEY = "prospecte.clients.filters";

    const search = document.getElementById("clientSearch");
    const person = document.getElementById("clientPersonFilter");
    const product = document.getElementById("clientProductFilter");
    const status = document.getElementById("clientStatusFilter");
    const mine = document.getElementById("clientMine");
    const clear = document.getElementById("clientClearFilters");
    const count = document.getElementById("clientVisibleCount");
    const noResults = document.getElementById("clientNoResults");
    const cards = Array.prototype.slice.call(grid.querySelectorAll(".client-card"));
    const currentUser = page.dataset.currentUser;

    /* Busca sem diferenciar acentos nem maiúsculas. */
    function normalize(text) {
        return (text || "")
            .toLowerCase()
            .normalize("NFD")
            .replace(/[̀-ͯ]/g, "");
    }

    cards.forEach(function (card) {
        card.searchText = normalize(card.dataset.search);
    });

    function matches(card, filters) {
        const data = card.dataset;

        if (filters.status && data.status !== filters.status) {
            return false;
        }

        if (filters.person === "none") {
            if (data.manager !== "none") {
                return false;
            }
        } else if (filters.person && filters.product) {
            if (data.assignments.indexOf(" " + filters.product + ":" + filters.person + " ") === -1) {
                return false;
            }
        } else if (filters.person) {
            if (data.people.indexOf(" " + filters.person + " ") === -1) {
                return false;
            }
        }

        if (filters.product && data.products.indexOf(" " + filters.product + " ") === -1) {
            return false;
        }

        if (filters.search && card.searchText.indexOf(filters.search) === -1) {
            return false;
        }

        return true;
    }

    function apply() {
        const filters = {
            search: normalize(search.value).trim(),
            person: person.value,
            product: product.value,
            status: status.value
        };

        let visible = 0;

        cards.forEach(function (card) {
            card.hidden = !matches(card, filters);

            if (!card.hidden) {
                visible += 1;
            }
        });

        count.textContent = visible;
        noResults.hidden = visible > 0;
        clear.hidden = !(filters.search || filters.person || filters.product || filters.status);
        mine.setAttribute(
            "aria-pressed", currentUser && filters.person === currentUser ? "true" : "false"
        );

        save();
    }

    function save() {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify({
                person: person.value,
                product: product.value,
                status: status.value
            }));
        } catch (error) {
            /* Sem armazenamento (aba anônima): só não lembra. */
        }
    }

    /* Volta só para valores que ainda existem nas listas. */
    function restore() {
        let saved = null;

        try {
            saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
        } catch (error) {
            saved = null;
        }

        if (!saved) {
            return;
        }

        [[person, saved.person], [product, saved.product], [status, saved.status]]
            .forEach(function (pair) {
                const select = pair[0];
                const value = pair[1] || "";

                if (Array.prototype.some.call(select.options, function (option) {
                    return option.value === value;
                })) {
                    select.value = value;
                }
            });
    }

    [person, product, status].forEach(function (select) {
        select.addEventListener("change", apply);
    });

    search.addEventListener("input", apply);

    mine.addEventListener("click", function () {
        person.value = person.value === currentUser ? "" : currentUser;
        apply();
    });

    clear.addEventListener("click", function () {
        search.value = "";
        person.value = "";
        product.value = "";
        status.value = "";
        apply();
    });

    restore();
    apply();

});
