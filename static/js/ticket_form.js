/* ============================================================
   TICKETS: formulário de pedido
   1. "Onde fica a tela?": selects em cascata a partir da árvore de
      services/screen_map.py (JSON em #screenTree). Trocar um nível
      limpa os de baixo; "Outro / não sei" abre um campo de texto.
   2. Anexos: arrastar e soltar, colar (Ctrl+V) ou escolher. Cada
      arquivo sobe assim que entra (a Vercel recusa requisições acima
      de 4,5 MB) e o formulário leva só os ids em attachment_ids.
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const form = document.querySelector("[data-ticket-form]");

    if (!form) {
        return;
    }


    /* --------------------------------------------------------
       ONDE FICA A TELA
       -------------------------------------------------------- */

    const screen = document.getElementById("ticketScreen");
    const treeScript = document.getElementById("screenTree");

    if (screen && treeScript) {
        const tree = JSON.parse(treeScript.textContent);
        const OTHER = screen.dataset.other;
        const OTHER_LABEL = screen.dataset.otherLabel;

        const levels = screen.querySelector("[data-screen-levels]");
        const otherBox = screen.querySelector("[data-screen-other]");
        const noteInput = screen.querySelector("[data-screen-note-input]");
        const keyHidden = screen.querySelector("[data-screen-key-input]");
        const noteHidden = screen.querySelector("[data-screen-note-hidden]");
        const pathBox = screen.querySelector("[data-screen-path]");
        const pathText = screen.querySelector("[data-screen-path-text]");

        const LEVEL_NAMES = ["Menu principal", "Seção", "Tela", "Detalhe"];

        /* Um select por nível: { select, nodes }. */
        let chain = [];

        function addLevel(nodes) {
            const depth = chain.length;
            const wrap = document.createElement("div");
            const select = document.createElement("select");

            wrap.className = "ticket-screen-level";
            select.className = "form-select";
            select.setAttribute(
                "aria-label",
                LEVEL_NAMES[depth] || "Nível " + (depth + 1)
            );

            const placeholder = document.createElement("option");
            placeholder.value = "";
            placeholder.textContent = depth === 0
                ? "Escolha o menu…"
                : "Escolha a tela (opcional)…";
            select.appendChild(placeholder);

            nodes.forEach(function (node) {
                const option = document.createElement("option");
                option.value = node.key;
                option.textContent = node.label;
                select.appendChild(option);
            });

            const other = document.createElement("option");
            other.value = OTHER;
            other.textContent = OTHER_LABEL;
            select.appendChild(other);

            if (depth > 0) {
                const arrow = document.createElement("i");
                arrow.className = "bi bi-chevron-right ticket-screen-arrow";
                arrow.setAttribute("aria-hidden", "true");
                wrap.appendChild(arrow);
            }

            wrap.appendChild(select);
            levels.appendChild(wrap);

            const level = { select: select, nodes: nodes, wrap: wrap };
            chain.push(level);

            select.addEventListener("change", function () {
                choose(chain.indexOf(level));
            });

            return level;
        }

        /* Escolheu algo no nível `index`: refaz os níveis de baixo. */
        function choose(index) {
            chain.slice(index + 1).forEach(function (level) {
                level.wrap.remove();
            });
            chain = chain.slice(0, index + 1);

            const level = chain[index];
            const node = level.nodes.find(function (item) {
                return item.key === level.select.value;
            });

            if (node && node.children.length) {
                addLevel(node.children);
            }

            sync();
        }

        /* Chave, caminho e campo "Outro" a partir dos selects. */
        function sync() {
            const keys = [];
            const labels = [];
            let other = false;

            chain.forEach(function (level) {
                const value = level.select.value;

                if (!value || other) {
                    return;
                }

                keys.push(value);

                if (value === OTHER) {
                    other = true;
                    return;
                }

                const node = level.nodes.find(function (item) {
                    return item.key === value;
                });
                labels.push(node ? node.label : value);
            });

            otherBox.hidden = !other;

            const note = other ? noteInput.value.trim() : "";

            if (other) {
                labels.push(note ? OTHER_LABEL + ": " + note : OTHER_LABEL);
            }

            keyHidden.value = keys.join(".");
            noteHidden.value = note;

            pathBox.hidden = labels.length === 0;
            pathText.textContent = labels.join(" > ");
            screen.classList.toggle("is-filled", labels.length > 0);
        }

        noteInput.addEventListener("input", sync);

        /* Começa pelo que já estava salvo (edição ou erro ao enviar). */
        addLevel(tree);

        const initial = (screen.dataset.screenKey || "").split(".").filter(Boolean);

        initial.forEach(function (key, index) {
            const level = chain[index];

            if (!level) {
                return;
            }

            const exists = Array.prototype.some.call(
                level.select.options,
                function (option) { return option.value === key; }
            );

            if (exists) {
                level.select.value = key;
                choose(index);
            }
        });

        noteInput.value = screen.dataset.screenNote || "";
        sync();
    }


    /* --------------------------------------------------------
       ANEXOS
       -------------------------------------------------------- */

    const box = document.getElementById("ticketAttachments");

    if (!box) {
        return;
    }

    const ZERO_ID = "00000000-0000-0000-0000-000000000000";
    const MAX_FILES = Number(box.dataset.maxFiles) || 10;
    const MAX_BYTES = (Number(box.dataset.maxMb) || 4) * 1024 * 1024;
    const ACCEPTED = [
        "image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"
    ];

    const dropzone = box.querySelector("[data-dropzone]");
    const fileInput = box.querySelector("[data-file-input]");
    const list = box.querySelector("[data-attachment-list]");
    const errorBox = box.querySelector("[data-attachments-error]");
    const submitButton = form.querySelector("[data-submit]");

    /* { id, name, size, isImage, url, state: "uploading"|"done"|"error", el } */
    let items = [];

    function humanSize(bytes) {
        if (bytes < 1024 * 1024) {
            return Math.max(1, Math.round(bytes / 1024)) + " KB";
        }
        return (bytes / (1024 * 1024)).toFixed(1).replace(".", ",") + " MB";
    }

    function showError(message) {
        errorBox.textContent = message || "";
        errorBox.hidden = !message;
    }

    function uploading() {
        return items.some(function (item) { return item.state === "uploading"; });
    }

    function syncSubmit() {
        if (submitButton) {
            submitButton.disabled = uploading();
        }
        box.classList.toggle("has-items", items.length > 0);
    }

    function render(item) {
        const li = item.el || document.createElement("li");

        li.className = "ticket-attachment is-" + item.state +
            (item.isImage ? " is-image" : " is-file");
        li.innerHTML = "";

        const thumb = document.createElement(item.url && item.state === "done" ? "a" : "span");
        thumb.className = "ticket-attachment-thumb";

        if (thumb.tagName === "A") {
            thumb.href = item.serverUrl || item.url;
            thumb.target = "_blank";
            thumb.rel = "noopener";
            thumb.setAttribute("aria-label", "Abrir " + item.name);
        }

        if (item.isImage && item.url) {
            const img = document.createElement("img");
            img.src = item.url;
            img.alt = "";
            img.loading = "lazy";
            thumb.appendChild(img);
        } else {
            const icon = document.createElement("i");
            icon.className = "bi bi-file-earmark-pdf";
            icon.setAttribute("aria-hidden", "true");
            thumb.appendChild(icon);
        }

        if (item.state === "uploading") {
            const spinner = document.createElement("span");
            spinner.className = "spinner-border spinner-border-sm ticket-attachment-spinner";
            spinner.setAttribute("role", "status");
            spinner.innerHTML = '<span class="visually-hidden">Enviando…</span>';
            thumb.appendChild(spinner);
        }

        const info = document.createElement("span");
        info.className = "ticket-attachment-info";

        const name = document.createElement("span");
        name.className = "ticket-attachment-name";
        name.textContent = item.name;
        name.title = item.name;

        const meta = document.createElement("small");
        meta.textContent = item.state === "uploading"
            ? "Enviando…"
            : item.state === "error"
                ? item.error
                : item.size;

        info.appendChild(name);
        info.appendChild(meta);

        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "ticket-attachment-remove";
        remove.setAttribute("aria-label", "Remover " + item.name);
        remove.title = "Remover";
        remove.innerHTML = '<i class="bi bi-x-lg" aria-hidden="true"></i>';
        remove.disabled = item.state === "uploading";
        remove.addEventListener("click", function () {
            removeItem(item);
        });

        li.appendChild(thumb);
        li.appendChild(info);
        li.appendChild(remove);

        /* Só os enviados vão no formulário, na ordem da lista. */
        if (item.state === "done" && item.id) {
            const hidden = document.createElement("input");
            hidden.type = "hidden";
            hidden.name = "attachment_ids";
            hidden.value = item.id;
            li.appendChild(hidden);
        }

        if (!item.el) {
            item.el = li;
            list.appendChild(li);
        }
    }

    function removeItem(item) {
        items = items.filter(function (other) { return other !== item; });
        item.el.remove();

        if (item.localUrl) {
            URL.revokeObjectURL(item.localUrl);
        }

        /* Pendente: apaga já do storage. Um anexo já salvo no pedido
           só sai quando o pedido for salvo sem ele. */
        if (item.id) {
            fetch(box.dataset.deleteUrl.replace(ZERO_ID, item.id), {
                method: "POST",
                headers: { "X-Requested-With": "fetch" },
                credentials: "same-origin"
            }).catch(function () { /* Limpeza; o servidor apaga depois. */ });
        }

        showError("");
        syncSubmit();
    }

    /* Print grande demais: reduz e regrava como JPEG. */
    function shrink(file) {
        if (!window.createImageBitmap || file.type === "image/gif") {
            return Promise.resolve(file);
        }

        return createImageBitmap(file).then(function (bitmap) {
            const attempts = [[2560, 0.85], [1920, 0.8], [1600, 0.7]];

            function attempt(index) {
                const sizeLimit = attempts[index][0];
                const scale = Math.min(1, sizeLimit / Math.max(bitmap.width, bitmap.height));
                const canvas = document.createElement("canvas");

                canvas.width = Math.round(bitmap.width * scale);
                canvas.height = Math.round(bitmap.height * scale);

                const context = canvas.getContext("2d");
                context.fillStyle = "#fff";
                context.fillRect(0, 0, canvas.width, canvas.height);
                context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);

                return new Promise(function (resolve) {
                    canvas.toBlob(resolve, "image/jpeg", attempts[index][1]);
                }).then(function (blob) {
                    if (blob && blob.size <= MAX_BYTES) {
                        return new File([blob], "print.jpg", { type: "image/jpeg" });
                    }

                    return index + 1 < attempts.length ? attempt(index + 1) : file;
                });
            }

            return attempt(0);
        }).catch(function () {
            return file;
        });
    }

    function pasteName(file, index) {
        /* Print colado chega como "image.png": dá um nome útil. */
        if (file.name && !/^image\.(png|jpe?g|gif|webp)$/i.test(file.name)) {
            return file.name;
        }

        const now = new Date();
        const stamp = [now.getHours(), now.getMinutes(), now.getSeconds()]
            .map(function (part) { return String(part).padStart(2, "0"); })
            .join("-");
        const extension = (file.type.split("/")[1] || "png").replace("jpeg", "jpg");

        return "print-" + stamp + (index ? "-" + (index + 1) : "") + "." + extension;
    }

    function upload(item, file) {
        const data = new FormData();
        data.append("file", file, item.name);

        return fetch(box.dataset.uploadUrl, {
            method: "POST",
            headers: { "X-Requested-With": "fetch" },
            credentials: "same-origin",
            body: data
        })
            .then(function (response) {
                return response.json().catch(function () {
                    return { ok: false, error: "Não foi possível enviar o arquivo." };
                });
            })
            .then(function (result) {
                if (!items.includes(item)) {
                    /* Removido enquanto subia: apaga o que chegou. */
                    if (result.ok) {
                        item.id = result.attachment.id;
                        removeItem(item);
                    }
                    return;
                }

                if (result.ok) {
                    item.id = result.attachment.id;
                    item.name = result.attachment.name;
                    item.size = result.attachment.size;
                    item.serverUrl = result.attachment.url;
                    item.state = "done";
                } else {
                    item.state = "error";
                    item.error = result.error || "Não foi possível enviar.";
                }
            })
            .catch(function () {
                item.state = "error";
                item.error = "Sem conexão. Remova e tente de novo.";
            })
            .then(function () {
                if (items.includes(item)) {
                    render(item);
                }
                syncSubmit();
            });
    }

    function addFiles(fileList, fromPaste) {
        const files = Array.prototype.slice.call(fileList || []);
        const problems = [];

        files.forEach(function (file, index) {
            if (items.length >= MAX_FILES) {
                problems.push("Cada pedido aceita até " + MAX_FILES + " arquivos.");
                return;
            }

            if (ACCEPTED.indexOf(file.type) === -1) {
                problems.push("“" + (file.name || "Arquivo") + "” não é imagem nem PDF.");
                return;
            }

            const isImage = file.type.indexOf("image/") === 0;
            const name = fromPaste ? pasteName(file, index) : file.name;
            const localUrl = isImage ? URL.createObjectURL(file) : null;
            const item = {
                id: null,
                name: name,
                size: humanSize(file.size),
                isImage: isImage,
                url: localUrl,
                localUrl: localUrl,
                state: "uploading"
            };

            items.push(item);
            render(item);

            const ready = file.size > MAX_BYTES && isImage
                ? shrink(file)
                : Promise.resolve(file);

            ready.then(function (finalFile) {
                if (finalFile.size > MAX_BYTES) {
                    item.state = "error";
                    item.error = "Passa de " + (MAX_BYTES / (1024 * 1024)) + " MB.";
                    render(item);
                    syncSubmit();
                    return;
                }

                /* Reduzido: virou JPEG, e o nome acompanha. */
                if (finalFile !== file) {
                    item.name = item.name.replace(/\.[^.]+$/, "") + ".jpg";
                }

                item.size = humanSize(finalFile.size);
                render(item);
                upload(item, finalFile);
            });
        });

        showError(problems.filter(function (text, index, all) {
            return all.indexOf(text) === index;
        }).join(" "));
        syncSubmit();
    }

    /* Escolher pelo botão (a área toda é clicável). */
    dropzone.addEventListener("click", function (event) {
        /* O clique do próprio input sobe até aqui: não repete. */
        if (event.target !== fileInput) {
            fileInput.click();
        }
    });

    dropzone.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            fileInput.click();
        }
    });

    fileInput.addEventListener("change", function () {
        addFiles(fileInput.files, false);
        fileInput.value = "";
    });

    /* Arrastar e soltar em qualquer lugar do formulário. */
    let dragDepth = 0;

    function hasFiles(event) {
        return event.dataTransfer &&
            Array.prototype.indexOf.call(event.dataTransfer.types || [], "Files") !== -1;
    }

    form.addEventListener("dragenter", function (event) {
        if (!hasFiles(event)) {
            return;
        }
        dragDepth += 1;
        dropzone.classList.add("is-dragging");
    });

    form.addEventListener("dragleave", function (event) {
        if (!hasFiles(event)) {
            return;
        }
        dragDepth = Math.max(0, dragDepth - 1);
        if (!dragDepth) {
            dropzone.classList.remove("is-dragging");
        }
    });

    form.addEventListener("dragover", function (event) {
        if (hasFiles(event)) {
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
        }
    });

    form.addEventListener("drop", function (event) {
        if (!hasFiles(event)) {
            return;
        }
        event.preventDefault();
        dragDepth = 0;
        dropzone.classList.remove("is-dragging");
        addFiles(event.dataTransfer.files, false);
    });

    /* Ctrl+V em qualquer lugar da página. Texto colado continua indo
       para o campo; só arquivos viram anexo. */
    document.addEventListener("paste", function (event) {
        const data = event.clipboardData;

        if (!data) {
            return;
        }

        const files = Array.prototype.slice.call(data.files || []);

        if (!files.length && data.items) {
            Array.prototype.forEach.call(data.items, function (entry) {
                if (entry.kind === "file") {
                    const file = entry.getAsFile();
                    if (file) {
                        files.push(file);
                    }
                }
            });
        }

        if (!files.length) {
            return;
        }

        /* Planilha ou documento colado num campo traz texto e uma
           imagem do trecho: aí vale o texto. */
        const target = event.target;
        const typing = target && (
            target.isContentEditable ||
            /^(INPUT|TEXTAREA)$/.test(target.tagName)
        );

        if (data.getData("text/plain")) {
            if (typing) {
                return;
            }
        } else {
            event.preventDefault();
        }

        addFiles(files, true);
    });

    /* Não envia com arquivo ainda subindo. */
    form.addEventListener("submit", function (event) {
        if (uploading()) {
            event.preventDefault();
            showError("Espere os arquivos terminarem de enviar.");
        }
    });

    /* Anexos que já estavam no pedido (ou do envio com erro). */
    try {
        JSON.parse(
            box.querySelector("[data-initial-attachments]").textContent || "[]"
        ).forEach(function (attachment) {
            const item = {
                id: attachment.id,
                name: attachment.name,
                size: attachment.size,
                isImage: attachment.is_image,
                url: attachment.url,
                serverUrl: attachment.url,
                state: "done"
            };
            items.push(item);
            render(item);
        });
    } catch (error) {
        /* Sem anexos para mostrar. */
    }

    syncSubmit();

});
