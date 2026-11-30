/* ============================================================
   TAREFAS: descrição em rich text (Quill 2)
   Cada <textarea data-rich-text> vira um editor. O textarea continua
   no formulário (escondido) e recebe o HTML a cada mudança; o
   servidor limpa tudo (services/rich_text.py).

   Imagens: colar (Ctrl+V), arrastar ou o botão da barra. Cada uma vai
   para /tarefas/imagens (data-upload-url) e entra no texto pelo
   endereço do app. Imagens dentro de um HTML copiado de outro site não
   vêm junto (o bucket é privado e o servidor recusa endereços de fora).

   Links: colar ou digitar um endereço (https://... ou www....) vira
   link clicável.
   ============================================================ */

(function () {

    if (typeof window.Quill === "undefined") {
        return;
    }

    const MAX_BYTES = 4 * 1024 * 1024;
    const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
    const URL_RE = /((?:https?:\/\/|www\.)[^\s<>"']+)/gi;
    const OWN_IMAGE = /^\/tarefas\/imagens\/[0-9a-f-]{36}$/i;

    const Delta = window.Quill.import("delta");

    function hrefFor(url) {
        return /^https?:\/\//i.test(url) ? url : "https://" + url;
    }

    /* Texto com endereços -> operações com o formato link. */
    function linkifyOps(text, attributes) {
        const ops = new Delta();
        let last = 0;

        text.replace(URL_RE, function (match, url, offset) {
            let clean = url;
            while (/[.,;:!?)]$/.test(clean)) {
                clean = clean.slice(0, -1);
            }
            if (offset > last) {
                ops.insert(text.slice(last, offset), attributes);
            }
            ops.insert(clean, Object.assign({}, attributes, { link: hrefFor(clean) }));
            last = offset + clean.length;
            return match;
        });

        if (last < text.length) {
            ops.insert(text.slice(last), attributes);
        }

        return ops;
    }

    function setup(textarea) {
        const form = textarea.closest("form");
        const uploadUrl = textarea.dataset.uploadUrl;

        const wrap = document.createElement("div");
        wrap.className = "rich-text-editor";
        const host = document.createElement("div");
        host.className = "rich-text-body";
        const status = document.createElement("p");
        status.className = "rich-text-status";
        status.hidden = true;
        status.setAttribute("role", "status");

        wrap.appendChild(host);
        wrap.appendChild(status);
        textarea.insertAdjacentElement("beforebegin", wrap);
        textarea.hidden = true;
        textarea.setAttribute("aria-hidden", "true");

        let uploading = 0;

        const quill = new window.Quill(host, {
            theme: "snow",
            placeholder: textarea.getAttribute("placeholder") || "",
            modules: {
                toolbar: {
                    container: [
                        ["bold", "italic", "underline", "strike"],
                        [{ list: "ordered" }, { list: "bullet" }],
                        ["blockquote", "code-block"],
                        ["link", "image"],
                        ["clean"]
                    ],
                    handlers: {
                        image: pickImage
                    }
                },
                clipboard: {
                    matchers: [
                        /* Endereço em texto colado: vira link. */
                        [Node.TEXT_NODE, function (node, delta) {
                            if (!URL_RE.test(node.data)) {
                                URL_RE.lastIndex = 0;
                                return delta;
                            }
                            URL_RE.lastIndex = 0;
                            const result = new Delta();
                            delta.ops.forEach(function (op) {
                                if (typeof op.insert === "string" && !(op.attributes && op.attributes.link)) {
                                    result.ops.push.apply(result.ops, linkifyOps(op.insert, op.attributes).ops);
                                } else {
                                    result.ops.push(op);
                                }
                            });
                            return result;
                        }],
                        /* Imagem de outro site num HTML colado: fica de fora. */
                        ["IMG", function (node, delta) {
                            const src = node.getAttribute("src") || "";
                            if (OWN_IMAGE.test(src)) {
                                return delta;
                            }
                            showStatus("Imagens copiadas de outro lugar não vêm junto com o texto. Cole a imagem em si (Ctrl+V) ou arraste o arquivo.", true);
                            return new Delta();
                        }]
                    ]
                }
            }
        });

        const toolbar = quill.getModule("toolbar").container;
        toolbar.querySelectorAll("button").forEach(function (button) {
            const name = (button.className.match(/ql-(\w[\w-]*)/) || [])[1];
            const labels = {
                bold: "Negrito", italic: "Itálico", underline: "Sublinhado",
                strike: "Riscado", list: button.value === "ordered" ? "Lista numerada" : "Lista",
                blockquote: "Citação", "code-block": "Código", link: "Link",
                image: "Imagem", clean: "Limpar formatação"
            };
            if (labels[name]) {
                button.setAttribute("aria-label", labels[name]);
                button.title = labels[name];
            }
        });

        quill.root.setAttribute("aria-label", "Descrição");
        if (textarea.id) {
            const label = document.querySelector('label[for="' + textarea.id + '"]');
            if (label) {
                label.addEventListener("click", function () { quill.focus(); });
            }
        }

        function showStatus(text, isError) {
            status.textContent = text || "";
            status.hidden = !text;
            status.classList.toggle("is-error", Boolean(isError));
        }

        function load(html) {
            quill.setContents([], "silent");
            if (html && html.trim()) {
                quill.clipboard.dangerouslyPasteHTML(0, html, "silent");
            }
            sync();
        }

        function isEmpty() {
            return !quill.getText().trim() && !quill.root.querySelector("img");
        }

        function sync() {
            textarea.value = isEmpty() ? "" : quill.root.innerHTML;
            textarea.dispatchEvent(new Event("input", { bubbles: true }));
        }

        quill.on("text-change", function (delta, old, source) {
            sync();

            /* Endereço digitado: vira link ao dar espaço ou Enter. */
            if (source !== "user") {
                return;
            }
            const last = delta.ops[delta.ops.length - 1];
            if (!last || typeof last.insert !== "string" || !/^[\s\n]$/.test(last.insert)) {
                return;
            }
            const selection = quill.getSelection();
            if (!selection) {
                return;
            }
            const end = selection.index - 1;
            const [leaf] = quill.getLeaf(end);
            const text = quill.getText(0, end);
            const match = text.match(/(?:https?:\/\/|www\.)[^\s]+$/i);

            if (match && leaf && !(quill.getFormat(end - 1, 1).link)) {
                let url = match[0];
                while (/[.,;:!?)]$/.test(url)) {
                    url = url.slice(0, -1);
                }
                quill.formatText(end - match[0].length, url.length, "link", hrefFor(url), "user");
            }
        });

        function upload(file) {
            if (IMAGE_TYPES.indexOf(file.type) === -1) {
                showStatus("Envie imagens PNG, JPG, GIF ou WebP.", true);
                return;
            }
            if (file.size > MAX_BYTES) {
                showStatus("A imagem passa de 4 MB.", true);
                return;
            }

            const range = quill.getSelection(true);
            const index = range ? range.index : quill.getLength();
            const body = new FormData();
            body.append("file", file, file.name || "imagem");

            uploading += 1;
            showStatus("Enviando imagem…");

            fetch(uploadUrl, {
                method: "POST",
                body: body,
                headers: { "X-Requested-With": "fetch" },
                credentials: "same-origin"
            })
                .then(function (response) { return response.json(); })
                .then(function (result) {
                    if (!result.ok) {
                        throw new Error(result.error || "");
                    }
                    quill.insertEmbed(index, "image", result.url, "user");
                    quill.setSelection(index + 1, 0, "silent");
                    showStatus("");
                })
                .catch(function (error) {
                    showStatus(error.message || "Não foi possível enviar a imagem. Tente de novo.", true);
                })
                .finally(function () {
                    uploading -= 1;
                });
        }

        function pickImage() {
            const input = document.createElement("input");
            input.type = "file";
            input.accept = IMAGE_TYPES.join(",");
            input.multiple = true;
            input.addEventListener("change", function () {
                Array.prototype.forEach.call(input.files, upload);
            });
            input.click();
        }

        function imageFiles(list) {
            return Array.prototype.filter.call(list || [], function (file) {
                return file.type && file.type.indexOf("image/") === 0;
            });
        }

        /* Antes do Quill: ele colaria a imagem em base64 no texto. */
        quill.root.addEventListener("paste", function (event) {
            const files = imageFiles(event.clipboardData && event.clipboardData.files);
            if (files.length) {
                event.preventDefault();
                event.stopPropagation();
                files.forEach(upload);
            }
        }, true);

        quill.root.addEventListener("drop", function (event) {
            const files = imageFiles(event.dataTransfer && event.dataTransfer.files);
            if (files.length) {
                event.preventDefault();
                event.stopPropagation();
                const point = quill.getSelection(true);
                if (!point) {
                    quill.setSelection(quill.getLength(), 0);
                }
                files.forEach(upload);
            }
        }, true);

        if (form) {
            form.addEventListener("submit", function (event) {
                if (uploading > 0) {
                    event.preventDefault();
                    showStatus("Aguarde o envio da imagem terminar para salvar.", true);
                    return;
                }
                sync();
            });

            /* "Limpar"/reabrir o formulário (modal de nova tarefa). */
            form.addEventListener("reset", function () {
                setTimeout(function () { load(""); }, 0);
            });
        }

        textarea.richEditor = { quill: quill, load: load };
        load(textarea.value);
    }

    function init() {
        document.querySelectorAll("textarea[data-rich-text]").forEach(function (textarea) {
            if (!textarea.richEditor) {
                setup(textarea);
            }
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
