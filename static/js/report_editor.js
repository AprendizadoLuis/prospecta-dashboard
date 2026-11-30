/* ============================================================
   EDITOR DO MODELO DO RELATÓRIO
   A lista de blocos vive em `blocks`; cada mudança redesenha a
   lista e, ao salvar, ela vai como JSON para o servidor, que valida
   tudo de novo (services/report_metrics.py).
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const config = window.REPORT_EDITOR;
    const container = document.getElementById("editorBlocks");
    const form = document.getElementById("layoutForm");

    if (!config || !container) {
        return;
    }

    const catalog = config.catalog;
    const blocks = JSON.parse(JSON.stringify(config.blocks));
    let initial = "";
    let submitting = false;

    const LIMIT_DIMENSIONS = ["campaign", "ad"];


    /* --------------------------------------------------------
       REGRAS (as mesmas do servidor)
       -------------------------------------------------------- */

    function allowed(metric, dimension) {
        const item = catalog.metrics[metric];
        return Boolean(item) && (dimension === "total" || item.scope === "all");
    }

    function dimensionOf(block) {
        if (block.type === "cards") return "total";
        if (block.type === "ads") return "ad";
        return block.dimension || "day";
    }

    function maxMetrics(block) {
        if (block.type === "chart" && block.chart === "doughnut") return 1;
        return catalog.max[block.type] || 1;
    }

    function firstAllowed(dimension, exclude) {
        const keys = Object.keys(catalog.metrics);

        for (let i = 0; i < keys.length; i += 1) {
            if (allowed(keys[i], dimension) && exclude.indexOf(keys[i]) === -1) {
                return keys[i];
            }
        }

        return "spend";
    }

    /* Depois de trocar recorte ou tipo de gráfico: tira as métricas que
       não existem mais e respeita o máximo. */
    function normalize(block) {
        if (block.type === "chart") {
            if (block.chart === "doughnut" && block.dimension === "day") {
                block.dimension = "gender";
            }

            if (!(block.dimension === "day" && (block.chart === "line" || block.chart === "bar"))) {
                block.show_log = false;
            }
        }

        if (!block.metrics) {
            return;
        }

        const dimension = dimensionOf(block);

        block.metrics = block.metrics.filter(function (metric) {
            return allowed(metric, dimension);
        }).slice(0, maxMetrics(block));

        if (!block.metrics.length) {
            block.metrics = [firstAllowed(dimension, [])];
        }
    }

    function newId() {
        return Math.random().toString(16).slice(2, 10);
    }

    const DEFAULTS = {
        cards: { size: "large", metrics: ["spend", "conversations", "cost_per_conversation"] },
        chart: { chart: "bar", dimension: "day", metrics: ["spend"], limit: 10, show_log: false },
        table: { dimension: "campaign", metrics: ["spend", "impressions", "link_clicks"], limit: 10 },
        ads: { metrics: ["spend", "link_clicks", "cpc"], limit: 6 },
        video: {},
        text: { body: "" }
    };


    /* --------------------------------------------------------
       ELEMENTOS
       -------------------------------------------------------- */

    function el(tag, attrs, children) {
        const node = document.createElement(tag);

        Object.keys(attrs || {}).forEach(function (key) {
            if (key === "text") {
                node.textContent = attrs[key];
            } else if (key === "html") {
                node.innerHTML = attrs[key];
            } else if (attrs[key] !== null && attrs[key] !== undefined && attrs[key] !== false) {
                node.setAttribute(key, attrs[key] === true ? "" : attrs[key]);
            }
        });

        (children || []).forEach(function (child) {
            if (child) node.appendChild(child);
        });

        return node;
    }

    function icon(name) {
        return el("i", { class: "bi " + name, "aria-hidden": "true" });
    }

    function field(label, control, extraClass) {
        const id = control.id || ("f" + newId());
        control.id = id;

        return el("div", { class: "editor-field " + (extraClass || "") }, [
            el("label", { for: id, text: label }),
            control
        ]);
    }

    function select(options, value, focusKey, onChange) {
        const node = el("select", { class: "form-select", "data-focus": focusKey });

        options.forEach(function (option) {
            node.appendChild(el("option", {
                value: option.value,
                text: option.label,
                selected: String(option.value) === String(value)
            }));
        });

        node.addEventListener("change", function () {
            onChange(node.value);
        });

        return node;
    }

    function metricSelect(value, dimension, focusKey, onChange) {
        const node = el("select", {
            class: "form-select",
            "data-focus": focusKey,
            "aria-label": "Métrica"
        });

        catalog.groups.forEach(function (group) {
            const keys = group.metrics.filter(function (key) {
                return allowed(key, dimension);
            });

            if (!keys.length) return;

            const optgroup = el("optgroup", { label: group.label });

            keys.forEach(function (key) {
                optgroup.appendChild(el("option", {
                    value: key,
                    text: catalog.metrics[key].label,
                    selected: key === value
                }));
            });

            node.appendChild(optgroup);
        });

        node.addEventListener("change", function () {
            onChange(node.value);
        });

        return node;
    }

    function smallButton(iconName, label, focusKey, onClick, disabled) {
        const button = el("button", {
            type: "button",
            class: "editor-icon-button",
            title: label,
            "aria-label": label,
            "data-focus": focusKey,
            disabled: Boolean(disabled)
        }, [icon(iconName)]);

        button.addEventListener("click", onClick);

        return button;
    }

    function move(list, from, to) {
        const item = list.splice(from, 1)[0];
        list.splice(to, 0, item);
    }


    /* --------------------------------------------------------
       LISTA DE MÉTRICAS DE UM BLOCO
       -------------------------------------------------------- */

    function metricList(block, index) {
        const dimension = dimensionOf(block);
        const max = maxMetrics(block);
        const list = el("ol", { class: "editor-metrics" });

        block.metrics.forEach(function (metric, position) {
            const key = "b" + index + "m" + position;

            list.appendChild(el("li", {}, [
                metricSelect(metric, dimension, key + "s", function (value) {
                    block.metrics[position] = value;
                    render();
                }),
                smallButton("bi-arrow-up", "Subir métrica", key + "u", function () {
                    move(block.metrics, position, position - 1);
                    render();
                }, position === 0),
                smallButton("bi-arrow-down", "Descer métrica", key + "d", function () {
                    move(block.metrics, position, position + 1);
                    render();
                }, position === block.metrics.length - 1),
                smallButton("bi-x-lg", "Remover métrica", key + "x", function () {
                    block.metrics.splice(position, 1);
                    render();
                }, block.metrics.length === 1)
            ]));
        });

        const wrap = el("div", { class: "editor-field editor-field-wide" }, [
            el("span", {
                class: "editor-label",
                text: max === 1 ? "Métrica" : "Métricas (até " + max + ")"
            }),
            list
        ]);

        if (block.metrics.length < max) {
            const add = el("button", {
                type: "button",
                class: "editor-add-metric",
                "data-focus": "b" + index + "add"
            }, [icon("bi-plus-lg"), document.createTextNode(" Adicionar métrica")]);

            add.addEventListener("click", function () {
                block.metrics.push(firstAllowed(dimension, block.metrics));
                render();
            });

            wrap.appendChild(add);
        }

        return wrap;
    }

    function options(map) {
        return Object.keys(map).map(function (key) {
            return { value: key, label: map[key] };
        });
    }

    function limitOptions(values) {
        return values.map(function (value) {
            return { value: value, label: "Mostrar " + value };
        });
    }


    /* --------------------------------------------------------
       CORPO DE CADA TIPO DE BLOCO
       -------------------------------------------------------- */

    function blockBody(block, index) {
        const body = el("div", { class: "editor-block-body" });
        const key = "b" + index;

        if (block.type === "cards") {
            body.appendChild(field("Tamanho", select(
                options(catalog.card_sizes), block.size, key + "size",
                function (value) { block.size = value; render(); }
            )));
            body.appendChild(metricList(block, index));
        }

        if (block.type === "chart") {
            body.appendChild(field("Tipo de gráfico", select(
                options(catalog.chart_types), block.chart, key + "chart",
                function (value) { block.chart = value; normalize(block); render(); }
            )));

            body.appendChild(field("Abrir os números", select(
                options(catalog.dimensions).filter(function (option) {
                    return !(block.chart === "doughnut" && option.value === "day");
                }),
                block.dimension, key + "dim",
                function (value) { block.dimension = value; normalize(block); render(); }
            )));

            if (LIMIT_DIMENSIONS.indexOf(block.dimension) !== -1) {
                body.appendChild(field("Quantidade", select(
                    limitOptions(catalog.limits.chart), block.limit, key + "limit",
                    function (value) { block.limit = Number(value); render(); }
                )));
            }

            body.appendChild(metricList(block, index));

            if (block.dimension === "day" && (block.chart === "line" || block.chart === "bar")) {
                const checkbox = el("input", {
                    type: "checkbox",
                    class: "form-check-input",
                    checked: Boolean(block.show_log),
                    "data-focus": key + "log"
                });

                checkbox.addEventListener("change", function () {
                    block.show_log = checkbox.checked;
                });

                body.appendChild(el("label", { class: "editor-check" }, [
                    checkbox,
                    document.createTextNode(" Mostrar as mudanças do log de otimizações no gráfico")
                ]));
            }
        }

        if (block.type === "table") {
            body.appendChild(field("Abrir os números", select(
                options(catalog.dimensions), block.dimension, key + "dim",
                function (value) { block.dimension = value; normalize(block); render(); }
            )));

            if (block.dimension !== "day") {
                body.appendChild(field("Linhas", select(
                    limitOptions(catalog.limits.table), block.limit, key + "limit",
                    function (value) { block.limit = Number(value); render(); }
                )));
            }

            body.appendChild(metricList(block, index));
        }

        if (block.type === "ads") {
            body.appendChild(field("Quantidade", select(
                limitOptions(catalog.limits.ads), block.limit, key + "limit",
                function (value) { block.limit = Number(value); render(); }
            )));
            body.appendChild(metricList(block, index));
        }

        if (block.type === "video") {
            body.appendChild(el("p", {
                class: "editor-hint",
                text: "Mostra quantas pessoas assistiram 3 segundos, 25%, 50%, 75% e 95% dos vídeos."
            }));
        }

        if (block.type === "text") {
            const area = el("textarea", {
                class: "form-control",
                rows: 4,
                maxlength: 4000,
                "data-focus": key + "body",
                placeholder: "Texto que aparece em todo relatório deste cliente. Dá para ajustar por período em \"Ajustar valores\"."
            });

            area.value = block.body || "";
            area.addEventListener("input", function () {
                block.body = area.value;
            });

            body.appendChild(field("Texto padrão", area, "editor-field-wide"));
        }

        return body;
    }


    /* --------------------------------------------------------
       DESENHO DA LISTA
       -------------------------------------------------------- */

    function render() {
        const focused = document.activeElement && document.activeElement.dataset
            ? document.activeElement.dataset.focus
            : null;

        container.innerHTML = "";

        blocks.forEach(function (block, index) {
            const type = catalog.block_types[block.type];
            const key = "b" + index;

            const title = el("input", {
                type: "text",
                class: "form-control editor-title",
                maxlength: 80,
                placeholder: block.type === "cards" ? "Título (opcional)" : type.label,
                "aria-label": "Título do bloco",
                "data-focus": key + "title"
            });

            title.value = block.title || "";
            title.addEventListener("input", function () {
                block.title = title.value;
            });

            container.appendChild(el("article", {
                class: "editor-block",
                id: "bloco-" + block.id
            }, [
                el("header", { class: "editor-block-header" }, [
                    el("span", { class: "editor-block-number", text: String(index + 1) }),
                    el("span", { class: "editor-block-type" }, [
                        icon(type.icon),
                        document.createTextNode(" " + type.label)
                    ]),
                    title,
                    el("div", { class: "editor-block-tools" }, [
                        smallButton("bi-arrow-up", "Subir bloco", key + "up", function () {
                            move(blocks, index, index - 1);
                            render();
                        }, index === 0),
                        smallButton("bi-arrow-down", "Descer bloco", key + "down", function () {
                            move(blocks, index, index + 1);
                            render();
                        }, index === blocks.length - 1),
                        smallButton("bi-copy", "Duplicar bloco", key + "dup", function () {
                            const copy = JSON.parse(JSON.stringify(block));
                            copy.id = newId();
                            blocks.splice(index + 1, 0, copy);
                            render();
                        }),
                        smallButton("bi-trash", "Remover bloco", key + "del", function () {
                            if (blocks.length === 1) {
                                alert("O relatório precisa de pelo menos um bloco.");
                                return;
                            }

                            blocks.splice(index, 1);
                            render();
                        })
                    ])
                ]),
                blockBody(block, index)
            ]));
        });

        if (focused) {
            const target = container.querySelector('[data-focus="' + focused + '"]');

            if (target && !target.disabled) {
                target.focus();
            }
        }
    }

    document.querySelectorAll("[data-add-block]").forEach(function (button) {
        button.addEventListener("click", function () {
            const type = button.dataset.addBlock;
            const block = Object.assign(
                { id: newId(), type: type, title: "" },
                JSON.parse(JSON.stringify(DEFAULTS[type]))
            );

            blocks.push(block);
            render();

            const node = document.getElementById("bloco-" + block.id);
            node.scrollIntoView({ behavior: "smooth", block: "center" });
            node.classList.add("is-highlighted");
        });
    });


    /* --------------------------------------------------------
       SALVAR E SAIR
       -------------------------------------------------------- */

    function dirty() {
        return JSON.stringify(blocks) !== initial;
    }

    form.addEventListener("submit", function () {
        document.getElementById("blocksJson").value = JSON.stringify(blocks);
        submitting = true;
    });

    /* Carregar um modelo pronto ou voltar ao padrão descarta o que
       foi mexido aqui. */
    document.querySelectorAll("[data-discard-check]").forEach(function (button) {
        button.addEventListener("click", function (event) {
            if (dirty() && !confirm("Descartar as mudanças que ainda não foram salvas?")) {
                event.preventDefault();
                return;
            }

            submitting = true;
        });
    });

    window.addEventListener("beforeunload", function (event) {
        if (!submitting && dirty()) {
            event.preventDefault();
            event.returnValue = "";
        }
    });

    blocks.forEach(normalize);
    initial = JSON.stringify(blocks);
    render();

    /* Veio do atalho de um bloco no relatório: leva até ele. */
    if (window.location.hash.indexOf("#bloco-") === 0) {
        const target = document.getElementById(window.location.hash.slice(1));

        if (target) {
            target.scrollIntoView({ block: "center" });
            target.classList.add("is-highlighted");
        }
    }
});
