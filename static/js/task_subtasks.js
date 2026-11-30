/* ============================================================
   TAREFAS: subtarefas (a checklist dentro da tarefa)
   Usado na edição da tarefa e no painel que abre pela lista e pelo
   Kanban. Cada mudança salva na hora; o servidor devolve a lista
   inteira, que é redesenhada.

   window.SubtaskList(root, opções):
     url        endereço POST da tarefa (/tarefas/<id>/subtarefas)
     subtasks   [{id, title, done, client_id, client_name, ...}]
     clients    [{id, name, avatar_url}] para "Uma por cliente"
     maxLength  tamanho máximo do título
     hint       texto pequeno no cabeçalho
     autofocus  já abre com o campo de nova subtarefa selecionado
     onClose    mostra o "×" de fechar (e o Esc) e é chamado nele
     onChange   função({subtasks, done, total}) a cada resposta
   ============================================================ */

(function () {

    function el(tag, className, text) {
        const node = document.createElement(tag);

        if (className) {
            node.className = className;
        }

        if (text !== undefined) {
            node.textContent = text;
        }

        return node;
    }

    function icon(name) {
        const node = el("i", "bi " + name);
        node.setAttribute("aria-hidden", "true");
        return node;
    }

    function clientAvatar(name, url) {
        const node = el("span", "subtask-client-avatar");
        node.setAttribute("aria-hidden", "true");

        if (url) {
            const img = document.createElement("img");
            img.src = url;
            img.alt = "";
            img.loading = "lazy";
            node.appendChild(img);
        } else {
            node.textContent = (name || "?").trim().slice(0, 2).toUpperCase();
        }

        return node;
    }

    /* Busca sem diferenciar acentos nem maiúsculas. */
    function normalize(text) {
        return (text || "")
            .toLowerCase()
            .normalize("NFD")
            .replace(/[\u0300-\u036f]/g, "");
    }

    function copy(list) {
        return (list || []).map(function (item) {
            return Object.assign({}, item);
        });
    }

    function countDone(list) {
        return list.filter(function (item) { return item.done; }).length;
    }

    window.SubtaskList = function (root, options) {

        const clients = options.clients || [];
        const maxLength = options.maxLength || 255;

        /* `confirmed` é o que o servidor confirmou; `subtasks`, o que a
           tela mostra (marcar e excluir aparecem antes da resposta). */
        let confirmed = copy(options.subtasks);
        let subtasks = copy(confirmed);
        let queue = Promise.resolve();
        let pending = 0;
        let chosen = {};

        const box = el("div", "subtasks");

        /* Cabeçalho: contagem e barra de progresso. */
        const head = el("div", "subtasks-head");
        const heading = el("span", "subtasks-heading", "☑️ Subtarefas");
        const count = el("span", "subtasks-count");
        const meter = el("span", "subtasks-meter");
        const meterFill = el("span");

        meter.setAttribute("aria-hidden", "true");
        meter.appendChild(meterFill);
        head.appendChild(heading);
        head.appendChild(count);
        head.appendChild(meter);

        if (options.hint) {
            head.appendChild(el("small", "subtasks-hint", options.hint));
        }

        if (options.onClose) {
            const close = el("button", "subtasks-close");
            close.type = "button";
            close.title = "Fechar";
            close.setAttribute("aria-label", "Fechar as subtarefas");
            close.appendChild(icon("bi-x-lg"));
            close.addEventListener("click", options.onClose);
            head.appendChild(close);
        }

        const list = el("ul", "subtasks-list");

        /* Nova subtarefa: Enter adiciona e o campo continua pronto para
           a próxima. Colar uma lista cria uma por linha. */
        const add = el("div", "subtasks-add");
        const input = el("input", "subtasks-add-input");
        const addButton = el("button", "subtasks-add-button", "Adicionar");

        input.type = "text";
        input.maxLength = maxLength;
        input.placeholder = "Nova subtarefa…";
        input.setAttribute("aria-label", "Nova subtarefa");
        input.autocomplete = "off";

        addButton.type = "button";
        addButton.hidden = true;

        add.appendChild(icon("bi-plus-lg"));
        add.appendChild(input);
        add.appendChild(addButton);

        /* "Uma por cliente": escolhe os clientes e cria um item para cada. */
        const clientsToggle = el("button", "subtasks-clients-toggle", "🏢 Uma por cliente");
        const picker = el("div", "subtasks-clients");
        const search = el("input", "form-control form-control-sm");
        const pickerList = el("div", "subtasks-clients-list");
        const pickerActions = el("div", "subtasks-clients-actions");
        const pickAll = el("button", "btn btn-light btn-sm", "Marcar todos");
        const pickCancel = el("button", "btn btn-light btn-sm", "Cancelar");
        const pickAdd = el("button", "btn btn-primary btn-sm");

        clientsToggle.type = "button";
        clientsToggle.title = "Criar uma subtarefa para cada cliente escolhido";
        clientsToggle.setAttribute("aria-expanded", "false");
        clientsToggle.hidden = !clients.length;

        search.type = "search";
        search.placeholder = "Buscar cliente";
        search.setAttribute("aria-label", "Buscar cliente");

        [pickAll, pickCancel, pickAdd].forEach(function (button) {
            button.type = "button";
        });

        pickerActions.appendChild(pickAll);
        pickerActions.appendChild(el("span", "subtasks-clients-spacer"));
        pickerActions.appendChild(pickCancel);
        pickerActions.appendChild(pickAdd);
        picker.appendChild(search);
        picker.appendChild(pickerList);
        picker.appendChild(pickerActions);
        picker.hidden = true;

        add.appendChild(clientsToggle);

        const error = el("p", "subtasks-error");
        error.setAttribute("role", "alert");
        error.hidden = true;

        box.appendChild(head);
        box.appendChild(list);
        box.appendChild(add);
        box.appendChild(picker);
        box.appendChild(error);
        root.replaceChildren(box);


        /* ----------------------------------------------------
           DESENHO
           ---------------------------------------------------- */

        function paintCounts() {
            const done = countDone(subtasks);
            const total = subtasks.length;

            count.textContent = !total
                ? "Nenhuma ainda"
                : done === total
                    ? "Tudo pronto · " + total + " de " + total
                    : done + " de " + total;

            meter.hidden = !total;
            meterFill.style.width = total ? Math.round(100 * done / total) + "%" : "0";
            box.classList.toggle("is-complete", total > 0 && done === total);
        }

        function doneTitle(item) {
            if (!item.done || !item.done_by_name) {
                return "";
            }

            return "Concluída por " + item.done_by_name +
                (item.done_label ? " em " + item.done_label : "");
        }

        function titleNode(item) {
            const title = el("span", "subtask-title", item.title);

            title.tabIndex = 0;
            title.setAttribute("role", "button");
            title.title = "Clique para renomear";
            title.addEventListener("click", function () {
                startRename(title, item);
            });
            title.addEventListener("keydown", function (event) {
                if (event.key === "Enter") {
                    event.preventDefault();
                    startRename(title, item);
                }
            });

            return title;
        }

        function row(item) {
            const li = el("li", "subtask-item" + (item.done ? " is-done" : ""));
            const check = el("input", "subtask-check");
            const remove = el("button", "subtask-delete");

            li.title = doneTitle(item);

            check.type = "checkbox";
            check.checked = item.done;
            check.setAttribute("aria-label", "Concluída: " + item.title);
            check.addEventListener("change", function () {
                item.done = check.checked;
                li.classList.toggle("is-done", item.done);
                li.title = "";
                paintCounts();
                send({ action: item.done ? "done" : "undone", subtask_id: item.id });
            });

            li.appendChild(check);

            if (item.client_id) {
                li.appendChild(clientAvatar(item.client_name, item.client_avatar_url));
            }

            li.appendChild(titleNode(item));

            remove.type = "button";
            remove.title = "Excluir subtarefa";
            remove.setAttribute("aria-label", "Excluir a subtarefa " + item.title);
            remove.appendChild(icon("bi-x-lg"));
            remove.addEventListener("click", function () {
                subtasks = subtasks.filter(function (other) { return other.id !== item.id; });
                render();
                send({ action: "delete", subtask_id: item.id });
                input.focus();
            });

            li.appendChild(remove);

            return li;
        }

        function render() {
            list.replaceChildren();

            subtasks.forEach(function (item) {
                list.appendChild(row(item));
            });

            list.hidden = !subtasks.length;
            paintCounts();

            if (!picker.hidden) {
                renderPicker();
            }
        }


        /* ----------------------------------------------------
           SALVAR (uma requisição por vez, na ordem)
           ---------------------------------------------------- */

        function showError(message) {
            error.textContent = message;
            error.hidden = false;
        }

        function send(fields) {
            const body = new FormData();

            Object.keys(fields).forEach(function (name) {
                [].concat(fields[name]).forEach(function (value) {
                    body.append(name, value);
                });
            });

            error.hidden = true;
            pending += 1;
            box.classList.add("is-saving");

            queue = queue.then(function () {
                return fetch(options.url, {
                    method: "POST",
                    body: body,
                    credentials: "same-origin",
                    headers: { "X-Requested-With": "fetch" }
                })
                    .then(function (response) {
                        return response.json().then(function (result) {
                            if (result.subtasks) {
                                confirmed = copy(result.subtasks);

                                if (options.onChange) {
                                    options.onChange({
                                        subtasks: copy(confirmed),
                                        done: countDone(confirmed),
                                        total: confirmed.length
                                    });
                                }
                            }

                            if (!response.ok || !result.ok) {
                                throw new Error(result.error || "");
                            }

                            /* Só redesenha quando não há outra mudança a
                               caminho (senão ela piscaria). */
                            if (pending === 1) {
                                subtasks = copy(confirmed);
                                render();
                            }
                        });
                    })
                    .catch(function (failure) {
                        subtasks = copy(confirmed);
                        render();
                        showError(
                            failure.message && failure.name !== "SyntaxError"
                                ? failure.message
                                : "Não foi possível salvar a subtarefa. " +
                                  "Recarregue a página e tente de novo."
                        );
                    })
                    .then(function () {
                        pending -= 1;
                        box.classList.toggle("is-saving", pending > 0);
                    });
            });
        }


        /* ----------------------------------------------------
           NOVA SUBTAREFA E RENOMEAR
           ---------------------------------------------------- */

        function addFromInput() {
            const text = input.value.trim();

            if (!text) {
                return;
            }

            input.value = "";
            addButton.hidden = true;
            send({ action: "add", title: text });
            input.focus();
        }

        input.addEventListener("input", function () {
            addButton.hidden = !input.value.trim();
        });

        input.addEventListener("keydown", function (event) {
            if (event.key === "Enter") {
                event.preventDefault();
                addFromInput();
            }
        });

        input.addEventListener("paste", function (event) {
            const text = (event.clipboardData || window.clipboardData).getData("text");

            if (text && /\r?\n/.test(text.trim())) {
                event.preventDefault();
                send({ action: "add", title: text });
            }
        });

        addButton.addEventListener("click", addFromInput);

        function startRename(title, item) {
            const field = el("input", "subtask-rename");
            let finished = false;

            field.type = "text";
            field.maxLength = maxLength;
            field.value = item.title;
            field.setAttribute("aria-label", "Novo nome da subtarefa");

            function finish(save) {
                if (finished) {
                    return;
                }

                finished = true;

                const text = field.value.replace(/\s+/g, " ").trim();

                if (save && text && text !== item.title) {
                    item.title = text;
                    send({ action: "rename", subtask_id: item.id, title: text });
                }

                field.replaceWith(titleNode(item));
            }

            field.addEventListener("keydown", function (event) {
                if (event.key === "Enter") {
                    event.preventDefault();
                    finish(true);
                } else if (event.key === "Escape") {
                    event.preventDefault();
                    event.stopPropagation();
                    finish(false);
                }
            });

            field.addEventListener("blur", function () {
                finish(true);
            });

            title.replaceWith(field);
            field.focus();
            field.select();
        }


        /* ----------------------------------------------------
           UMA POR CLIENTE
           ---------------------------------------------------- */

        function available() {
            const taken = {};

            subtasks.forEach(function (item) {
                if (item.client_id) {
                    taken[item.client_id] = true;
                }
            });

            return clients.filter(function (client) { return !taken[client.id]; });
        }

        function paintPickAdd() {
            const total = Object.keys(chosen).length;

            pickAdd.textContent = total
                ? "Adicionar " + total + (total === 1 ? " cliente" : " clientes")
                : "Adicionar";
            pickAdd.disabled = !total;
        }

        function renderPicker() {
            const term = normalize(search.value).trim();
            const choices = available();

            pickerList.replaceChildren();

            choices.forEach(function (client) {
                if (term && normalize(client.name).indexOf(term) === -1) {
                    return;
                }

                const label = el("label", "subtasks-client-option");
                const checkbox = el("input");

                checkbox.type = "checkbox";
                checkbox.value = client.id;
                checkbox.checked = Boolean(chosen[client.id]);
                checkbox.addEventListener("change", function () {
                    if (checkbox.checked) {
                        chosen[client.id] = true;
                    } else {
                        delete chosen[client.id];
                    }

                    paintPickAdd();
                });

                label.appendChild(checkbox);
                label.appendChild(clientAvatar(client.name, client.avatar_url));
                label.appendChild(el("span", "", client.name));
                pickerList.appendChild(label);
            });

            if (!pickerList.children.length) {
                pickerList.appendChild(el(
                    "p",
                    "subtasks-clients-empty",
                    choices.length ? "Nenhum cliente com esse nome." : "Todos os clientes já estão na lista."
                ));
            }

            paintPickAdd();
        }

        function setPicker(open) {
            picker.hidden = !open;
            clientsToggle.setAttribute("aria-expanded", open ? "true" : "false");
            clientsToggle.classList.toggle("is-active", open);

            if (open) {
                chosen = {};
                search.value = "";
                renderPicker();
                search.focus();
            }
        }

        clientsToggle.addEventListener("click", function () {
            setPicker(picker.hidden);
        });

        search.addEventListener("input", renderPicker);

        search.addEventListener("keydown", function (event) {
            if (event.key === "Enter") {
                event.preventDefault();
            }
        });

        pickAll.addEventListener("click", function () {
            pickerList.querySelectorAll('input[type="checkbox"]').forEach(function (checkbox) {
                checkbox.checked = true;
                chosen[checkbox.value] = true;
            });

            paintPickAdd();
        });

        pickCancel.addEventListener("click", function () {
            setPicker(false);
            input.focus();
        });

        pickAdd.addEventListener("click", function () {
            const ids = Object.keys(chosen);

            if (!ids.length) {
                return;
            }

            /* Na ordem em que os clientes aparecem na lista. */
            ids.sort(function (a, b) {
                return clients.findIndex(function (c) { return c.id === a; }) -
                    clients.findIndex(function (c) { return c.id === b; });
            });

            send({ action: "add_clients", client_ids: ids });
            setPicker(false);
            input.focus();
        });

        /* Esc fecha o que estiver aberto: a escolha de clientes e depois
           o painel (na lista). */
        box.addEventListener("keydown", function (event) {
            if (event.key !== "Escape") {
                return;
            }

            if (!picker.hidden) {
                event.preventDefault();
                setPicker(false);
                input.focus();
            } else if (options.onClose) {
                event.preventDefault();
                options.onClose();
            }
        });

        render();

        if (options.autofocus) {
            input.focus();
        }

        const api = {
            set: function (items) {
                confirmed = copy(items);
                subtasks = copy(confirmed);
                render();
            },
            focus: function () {
                input.focus();
            }
        };

        root.subtaskList = api;

        return api;
    };


    /* Edição da tarefa: monta a checklist que já vem na página. */
    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("[data-subtasks-editor]").forEach(function (root) {
            window.SubtaskList(root, {
                url: root.dataset.url,
                subtasks: JSON.parse(root.dataset.subtasks || "[]"),
                clients: window.TASK_CLIENTS || [],
                maxLength: Number(root.dataset.maxLength) || 255,
                hint: "Salvas na hora, sem precisar do “Salvar alterações”."
            });
        });
    });

})();
