/* ============================================================
   TAREFAS: campo "Produto"
   Separa os produtos contratados pelo cliente escolhido e, na
   criação, já marca o padrão para quem está criando:

     1. o produto padrão do tipo de usuário (Configurações → Produtos):
        gestor de tráfego -> Gestão de tráfego pago, social media ->
        Social media;
     2. senão, o produto do cliente em que a pessoa é a responsável;
     3. senão, o único produto que o cliente tem.

   Designer não tem produto padrão: a tarefa já vem com o tipo Design.
   Depois que a pessoa mexe no campo, ele não muda mais sozinho.

   Os dados vêm de window.TASK_PRODUCT_DATA (routes/tasks.py).
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const data = window.TASK_PRODUCT_DATA;

    if (!data) {
        return;
    }

    const user = data.user || {};
    const names = {};

    data.products.forEach(function (product) {
        names[product.id] = product.name;
    });

    const roleProduct = data.products.find(function (product) {
        return product.default_role && product.default_role === user.role;
    });

    document.querySelectorAll("[data-product-select]").forEach(function (select) {

        const form = select.closest("form");
        const clientSelect = form.querySelector('[name="client_id"]');
        const typeSelect = form.querySelector('[name="task_type"]');
        const auto = select.hasAttribute("data-product-auto");

        /* Opções que vieram do servidor (inclui um produto desativado
           que a tarefa já tinha). */
        const extra = Array.prototype.slice.call(select.options)
            .filter(function (option) {
                return option.value && !names[option.value];
            })
            .map(function (option) {
                return { id: option.value, name: option.textContent.trim() };
            });

        let touched = false;

        function clientInfo() {
            return (clientSelect && data.clients[clientSelect.value]) ||
                { manager: null, products: {} };
        }

        function option(id, name) {
            const node = document.createElement("option");
            node.value = id;
            node.textContent = name;
            return node;
        }

        /* Contratados pelo cliente primeiro; os outros ficam disponíveis
           num grupo à parte. */
        function rebuild() {
            const selected = select.value;
            const contracted = clientInfo().products;
            const mine = document.createElement("optgroup");
            const others = document.createElement("optgroup");

            mine.label = "Contratados pelo cliente";
            others.label = "Outros produtos";

            data.products.concat(extra).forEach(function (product) {
                (product.id in contracted ? mine : others)
                    .appendChild(option(product.id, product.name));
            });

            select.replaceChildren(option("", "Sem produto"));

            if (mine.children.length) {
                select.appendChild(mine);
            }

            if (others.children.length) {
                select.appendChild(others);
            }

            select.value = selected;
        }

        function suggestion() {
            if (user.role === "designer") {
                return "";
            }

            if (roleProduct) {
                return roleProduct.id;
            }

            const contracted = clientInfo().products;
            const ids = Object.keys(contracted);
            const ownProduct = ids.find(function (id) {
                return contracted[id] && contracted[id] === user.id;
            });

            if (ownProduct) {
                return ownProduct;
            }

            return ids.length === 1 ? ids[0] : "";
        }

        function sync() {
            rebuild();

            if (auto && !touched) {
                select.value = suggestion();
            }
        }

        select.addEventListener("change", function () {
            touched = true;
        });

        if (clientSelect) {
            clientSelect.addEventListener("change", sync);
        }

        /* Designer: a tarefa nasce como Design. */
        if (auto && user.role === "designer" && typeSelect && !typeSelect.value) {
            typeSelect.value = "design";
        }

        if (form) {
            form.addEventListener("reset", function () {
                touched = false;
                setTimeout(function () {
                    sync();

                    if (auto && user.role === "designer" && typeSelect) {
                        typeSelect.value = "design";
                    }
                }, 0);
            });
        }

        sync();

    });

});
