/* ============================================================
   TAREFAS: lista de pessoas da tarefa
   Quem já está aparece em lista, cada um com "×" para tirar, e o
   "+ Adicionar pessoa" logo abaixo. Usado no formulário (campos
   escondidos assignee_ids) e no pop-up da lista de tarefas.

   window.PeopleEditor(root, opções):
     users     [{id, name, avatar_url}] que podem ser adicionadas
     selected  [{id, name, avatar_url}] que já estão na tarefa
     inputName nome dos campos escondidos (formulário) ou null
     disabled  só mostra a lista, sem mexer
     minOne    não deixa tirar a última pessoa (pop-up)
     onChange  função(ids, anteriores) a cada mudança
   ============================================================ */

(function () {

    function initial(name) {
        return (name || "?").trim().charAt(0).toUpperCase();
    }

    function avatar(person) {
        const node = document.createElement("span");
        node.className = "task-avatar";
        node.setAttribute("aria-hidden", "true");

        if (person.avatar_url) {
            const img = document.createElement("img");
            img.src = person.avatar_url;
            img.alt = "";
            img.loading = "lazy";
            node.appendChild(img);
        } else {
            node.textContent = initial(person.name);
        }

        return node;
    }

    window.PeopleEditor = function (root, options) {

        const known = {};
        let selected = [];
        let initialIds = [];

        (options.users || []).concat(options.selected || []).forEach(function (person) {
            known[person.id] = known[person.id] || person;
        });

        selected = (options.selected || []).map(function (person) { return person.id; });
        initialIds = selected.slice();

        const list = document.createElement("ul");
        list.className = "people-list";

        const add = document.createElement("select");
        add.className = "form-select form-select-sm people-add";
        add.setAttribute("aria-label", "Adicionar pessoa");

        root.replaceChildren(list);

        if (!options.disabled) {
            root.appendChild(add);
        }

        function render() {
            list.replaceChildren();

            selected.forEach(function (personId) {
                const person = known[personId] || { id: personId, name: "Usuário" };
                const item = document.createElement("li");
                item.className = "people-item";

                item.appendChild(avatar(person));

                const name = document.createElement("span");
                name.className = "people-name";
                name.textContent = person.name;
                item.appendChild(name);

                if (options.inputName) {
                    const input = document.createElement("input");
                    input.type = "hidden";
                    input.name = options.inputName;
                    input.value = personId;
                    item.appendChild(input);
                }

                if (!options.disabled) {
                    const remove = document.createElement("button");
                    remove.type = "button";
                    remove.className = "people-remove";
                    remove.innerHTML = '<i class="bi bi-x-lg" aria-hidden="true"></i>';
                    remove.setAttribute("aria-label", "Tirar " + person.name + " da tarefa");
                    remove.disabled = Boolean(options.minOne) && selected.length === 1;
                    remove.title = remove.disabled
                        ? "A tarefa precisa de pelo menos uma pessoa"
                        : "Tirar da tarefa";
                    remove.addEventListener("click", function () {
                        change(selected.filter(function (id) { return id !== personId; }));
                    });
                    item.appendChild(remove);
                }

                list.appendChild(item);
            });

            if (!selected.length) {
                const empty = document.createElement("li");
                empty.className = "people-empty";
                empty.textContent = "Ninguém ainda.";
                list.appendChild(empty);
            }

            /* "+ Adicionar pessoa" só com quem ainda não está. As opções
               são recriadas porque o Safari ignora "hidden" em <option>. */
            add.replaceChildren();

            const placeholder = document.createElement("option");
            placeholder.value = "";
            placeholder.textContent = "+ Adicionar pessoa";
            add.appendChild(placeholder);

            (options.users || []).forEach(function (person) {
                if (selected.indexOf(person.id) === -1) {
                    const option = document.createElement("option");
                    option.value = person.id;
                    option.textContent = person.name;
                    add.appendChild(option);
                }
            });

            add.hidden = add.options.length === 1;
        }

        function change(ids, silent) {
            const previous = selected.slice();
            selected = ids.slice();
            render();

            if (!silent) {
                root.dispatchEvent(new Event("change", { bubbles: true }));

                if (options.onChange) {
                    options.onChange(selected.slice(), previous);
                }
            }
        }

        add.addEventListener("change", function () {
            if (add.value) {
                change(selected.concat([add.value]));
                add.focus();
            }
        });

        render();

        const api = {
            ids: function () { return selected.slice(); },
            add: function (personId) {
                if (selected.indexOf(personId) === -1 && known[personId]) {
                    change(selected.concat([personId]));
                }
            },
            set: function (ids) { change(ids, true); },
            reset: function () { change(initialIds, true); }
        };

        root.peopleEditor = api;

        return api;
    };


    /* Formulários: monta o campo, cobra pelo menos uma pessoa ao enviar
       e volta ao início quando o formulário é limpo. */
    document.addEventListener("DOMContentLoaded", function () {

        document.querySelectorAll("[data-people-editor]").forEach(function (root) {

            const editor = window.PeopleEditor(root, {
                users: JSON.parse(root.dataset.users || "[]"),
                selected: JSON.parse(root.dataset.selected || "[]"),
                inputName: "assignee_ids",
                disabled: root.hasAttribute("data-disabled")
            });

            const form = root.closest("form");
            const error = form && form.querySelector("[data-assignee-error]");

            if (!form) {
                return;
            }

            root.addEventListener("change", function () {
                if (error && editor.ids().length) {
                    error.hidden = true;
                }
            });

            form.addEventListener("submit", function (event) {
                if (root.hasAttribute("data-disabled") || editor.ids().length) {
                    return;
                }

                event.preventDefault();

                if (error) {
                    error.hidden = false;
                }

                const add = root.querySelector(".people-add");

                if (add) {
                    add.focus();
                }
            });

            form.addEventListener("reset", function () {
                editor.reset();

                if (error) {
                    error.hidden = true;
                }
            });

        });

    });

})();
