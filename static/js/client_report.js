/* ============================================================
   RELATÓRIO DO CLIENTE
   - Períodos rápidos
   - Atualização com a Meta em segundo plano (relatório salvo no banco)
   - Gráficos dos blocos do modelo, com o log de otimizações
   - Ajuste manual de valores e textos antes de exportar
   - Baixar PDF
   ============================================================ */

document.addEventListener("DOMContentLoaded", function () {

    const page = document.getElementById("clientReport");

    if (!page) {
        return;
    }


    /* --------------------------------------------------------
       PERÍODOS RÁPIDOS
       -------------------------------------------------------- */

    const sinceInput = document.getElementById("since");
    const untilInput = document.getElementById("until");

    function isoDate(value) {
        const month = String(value.getMonth() + 1).padStart(2, "0");
        const day = String(value.getDate()).padStart(2, "0");
        return value.getFullYear() + "-" + month + "-" + day;
    }

    document.querySelectorAll(".quick-period-button").forEach(function (button) {
        button.addEventListener("click", function () {
            const today = new Date();
            let since = today;
            let until = today;

            if (button.dataset.period === "current-month") {
                since = new Date(today.getFullYear(), today.getMonth(), 1);
            } else if (button.dataset.period === "previous-month") {
                since = new Date(today.getFullYear(), today.getMonth() - 1, 1);
                until = new Date(today.getFullYear(), today.getMonth(), 0);
            } else if (button.dataset.period === "15-days") {
                since = new Date(today);
                since.setDate(today.getDate() - 14);
            }

            sinceInput.value = isoDate(since);
            untilInput.value = isoDate(until);
            sinceInput.closest("form").submit();
        });
    });


    /* --------------------------------------------------------
       ATUALIZAÇÃO COM A META
       A tela mostra o relatório salvo. Sem relatório (primeira vez)
       ou com dados velhos, busca em segundo plano e recarrega.
       -------------------------------------------------------- */

    const AUTO_INTERVAL_MS = 5 * 60 * 1000;
    const status = document.getElementById("reportSyncStatus");
    const refreshButton = document.getElementById("reportRefresh");
    const errorBox = document.getElementById("reportError");
    const loading = document.getElementById("reportLoading");
    const hasSnapshot = page.dataset.hasSnapshot === "true";

    function showError(message) {
        errorBox.querySelector("span").textContent = message;
        errorBox.hidden = false;
    }

    function refresh(force) {
        if (refreshButton) {
            refreshButton.disabled = true;
        }

        page.classList.add("is-syncing");
        status.textContent = hasSnapshot
            ? "Atualizando dados da Meta…"
            : "Buscando dados da Meta…";

        fetch(page.dataset.refreshUrl, {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "Content-Type": "application/json",
                "X-Requested-With": "fetch"
            },
            body: JSON.stringify({
                since: page.dataset.since,
                until: page.dataset.until,
                force: force
            })
        })
            .then(function (response) {
                return response.json().catch(function () {
                    return { success: false };
                });
            })
            .then(function (data) {
                if (!data.success) {
                    throw new Error(data.error || "");
                }

                window.location.reload();
            })
            .catch(function (error) {
                if (loading) {
                    loading.hidden = true;
                }

                showError(
                    (error.message || "Não foi possível buscar os dados da Meta agora.") +
                    (hasSnapshot ? " Mostrando o último relatório salvo." : "")
                );

                status.textContent = hasSnapshot
                    ? "Mostrando o último relatório salvo"
                    : "Relatório ainda não gerado para este período";

                if (refreshButton) {
                    refreshButton.disabled = false;
                }

                page.classList.remove("is-syncing");
            });
    }

    if (refreshButton) {
        refreshButton.addEventListener("click", function () {
            refresh(true);
        });
    }

    /* Automático no máximo uma vez a cada 5 minutos por período, para
       uma falha da Meta não virar um ciclo de recarregamentos. */
    if (
        page.dataset.canFetch === "true" &&
        (!hasSnapshot || page.dataset.stale === "true")
    ) {
        const key = "reportRefresh:" + page.dataset.refreshUrl + ":" +
            page.dataset.since + ":" + page.dataset.until;
        let last = 0;

        try {
            last = Number(sessionStorage.getItem(key)) || 0;
        } catch (error) { /* armazenamento indisponível */ }

        if (!hasSnapshot || Date.now() - last > AUTO_INTERVAL_MS) {
            try {
                sessionStorage.setItem(key, String(Date.now()));
            } catch (error) { /* armazenamento indisponível */ }

            refresh(false);
        }
    }


    /* --------------------------------------------------------
       MINIATURAS QUE EXPIRARAM
       -------------------------------------------------------- */

    function thumbFallback(img) {
        const placeholder = document.createElement("div");
        placeholder.className = "report-ad-placeholder";
        placeholder.innerHTML = '<i class="bi bi-image"></i>';
        img.replaceWith(placeholder);
    }

    document.querySelectorAll("img[data-ad-thumb]").forEach(function (img) {
        if (img.complete && img.naturalWidth === 0) {
            thumbFallback(img);
        } else {
            img.addEventListener("error", function () {
                thumbFallback(img);
            });
        }
    });


    /* --------------------------------------------------------
       GRÁFICOS
       -------------------------------------------------------- */

    const COLORS = ["#1769e0", "#f08c00"];
    const PALETTE = [
        "#1769e0", "#f08c00", "#12b886", "#7048e8",
        "#e8590c", "#0ca678", "#d6336c", "#5c7cfa"
    ];

    function formatValue(value, kind) {
        if (value === null || value === undefined) {
            return "–";
        }

        const number = Number(value);
        const fixed = function (decimals) {
            return number.toLocaleString("pt-BR", {
                minimumFractionDigits: decimals,
                maximumFractionDigits: decimals
            });
        };

        if (kind === "money") return "R$ " + fixed(2);
        if (kind === "pct") return fixed(2) + "%";
        if (kind === "ratio") return fixed(2) + "x";
        if (kind === "decimal") return fixed(2);
        return fixed(0);
    }

    function axisTick(kind) {
        return function (value) {
            if (kind === "money") {
                return "R$ " + Number(value).toLocaleString("pt-BR", { maximumFractionDigits: 0 });
            }

            if (kind === "pct") return Number(value).toLocaleString("pt-BR") + "%";
            if (kind === "ratio") return Number(value).toLocaleString("pt-BR") + "x";
            return Number(value).toLocaleString("pt-BR");
        };
    }

    /* ---------- Log de otimizações (marcadores no gráfico por dia) ---------- */

    const markers = window.REPORT_MARKERS || [];
    const logCategories = window.REPORT_LOG_CATEGORIES || [];
    const categoryByKey = {};

    logCategories.forEach(function (category) {
        categoryByKey[category.key] = category;
    });

    const hiddenCategories = new Set();
    const MARKER_INK = "#102b63";
    const glyphs = {};

    document.querySelectorAll("[data-log-glyph]").forEach(function (icon) {
        const content = getComputedStyle(icon, "::before").content || "";
        glyphs[icon.dataset.logGlyph] = content.replace(/["']/g, "");
    });

    function visibleMarkers(dates) {
        const byIndex = {};

        markers.forEach(function (marker) {
            const index = dates.indexOf(marker.date);
            const items = marker.items.filter(function (item) {
                return !hiddenCategories.has(item.category);
            });

            if (index !== -1 && items.length) {
                byIndex[index] = items;
            }
        });

        return byIndex;
    }

    function markerColor(items) {
        const same = items.every(function (item) {
            return item.category === items[0].category;
        });

        return same && categoryByKey[items[0].category]
            ? categoryByKey[items[0].category].color
            : MARKER_INK;
    }

    function wrapText(text, width) {
        const lines = [];
        let line = "";

        String(text || "").split(/\s+/).forEach(function (word) {
            if ((line + " " + word).trim().length > width && line) {
                lines.push(line);
                line = word;
            } else {
                line = (line + " " + word).trim();
            }
        });

        if (line) lines.push(line);
        return lines;
    }

    function markerLines(items) {
        const lines = ["", items.length === 1
            ? "1 mudança neste dia"
            : items.length + " mudanças neste dia"];

        items.forEach(function (item) {
            lines.push("");
            lines.push(item.time + " · " + item.category_label + " · " + item.author);
            wrapText(item.summary, 58).forEach(function (text) { lines.push(text); });

            if (item.hypothesis) {
                wrapText("Hipótese: " + item.hypothesis, 58).forEach(function (text) {
                    lines.push(text);
                });
            }
        });

        return lines;
    }

    function markersPlugin(dates) {
        return {
            id: "optimizationMarkers",

            afterDatasetsDraw: function (chart) {
                const byIndex = visibleMarkers(dates);
                const area = chart.chartArea;
                const ctx = chart.ctx;

                Object.keys(byIndex).forEach(function (index) {
                    const items = byIndex[index];
                    const x = chart.scales.x.getPixelForValue(Number(index));
                    const color = markerColor(items);
                    const y = area.top - 13;

                    ctx.save();

                    ctx.strokeStyle = color;
                    ctx.lineWidth = 1.5;
                    ctx.setLineDash([4, 4]);
                    ctx.beginPath();
                    ctx.moveTo(x, area.top);
                    ctx.lineTo(x, area.bottom);
                    ctx.stroke();
                    ctx.setLineDash([]);

                    ctx.fillStyle = color;
                    ctx.beginPath();
                    ctx.arc(x, y, 10, 0, Math.PI * 2);
                    ctx.fill();

                    ctx.fillStyle = "#ffffff";
                    ctx.textAlign = "center";
                    ctx.textBaseline = "middle";

                    if (items.length > 1) {
                        ctx.font = "700 11px system-ui, -apple-system, 'Segoe UI', sans-serif";
                        ctx.fillText(String(items.length), x, y + 0.5);
                    } else {
                        ctx.font = "11px 'bootstrap-icons'";
                        ctx.fillText(glyphs[items[0].category] || "•", x, y + 0.5);
                    }

                    ctx.restore();
                });
            }
        };
    }

    /* ---------- Montagem de cada gráfico ---------- */

    const charts = [];

    function buildChart(canvas, view) {
        const kinds = view.datasets.map(function (dataset) { return dataset.kind; });
        const twoAxes = view.datasets.length > 1 && kinds[0] !== kinds[1];
        const isDoughnut = view.chart === "doughnut";
        const horizontal = view.chart === "bar_h";

        const datasets = view.datasets.map(function (dataset, index) {
            const color = COLORS[index % COLORS.length];

            /* Barras com duas métricas: a segunda vira linha por cima. */
            const asLine = view.chart === "line" ||
                (view.chart === "bar" && index === 1);

            const item = {
                label: dataset.label,
                data: dataset.values,
                kind: dataset.kind,
                yAxisID: twoAxes && index === 1 ? "y2" : (horizontal ? undefined : "y")
            };

            if (isDoughnut) {
                item.backgroundColor = PALETTE;
                item.borderWidth = 2;
                return item;
            }

            if (asLine) {
                item.type = "line";
                item.borderColor = color;
                item.backgroundColor = color;
                item.borderWidth = 2;
                item.tension = 0.35;
                item.pointRadius = view.labels.length > 40 ? 0 : 2;
                item.order = 0;
            } else {
                item.type = "bar";
                item.backgroundColor = color;
                item.borderRadius = 6;
                item.order = 1;
            }

            return item;
        });

        const options = {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: isDoughnut ? "nearest" : "index", intersect: isDoughnut },
            layout: { padding: { top: view.show_log ? 28 : 8 } },
            plugins: {
                legend: {
                    display: isDoughnut || view.datasets.length > 1,
                    position: "bottom"
                },
                tooltip: {
                    callbacks: {
                        label: function (context) {
                            const dataset = context.dataset;
                            const label = isDoughnut ? context.label : dataset.label;
                            return " " + label + ": " + formatValue(context.raw, dataset.kind);
                        },
                        afterBody: function (items) {
                            if (!view.show_log || !items.length) return [];
                            const dayItems = visibleMarkers(view.dates)[items[0].dataIndex];
                            return dayItems ? markerLines(dayItems) : [];
                        }
                    }
                }
            }
        };

        if (!isDoughnut) {
            const valueAxis = horizontal ? "x" : "y";

            options.indexAxis = horizontal ? "y" : "x";
            options.scales = {};
            options.scales[valueAxis] = {
                beginAtZero: true,
                ticks: { callback: axisTick(kinds[0]) }
            };

            if (twoAxes && !horizontal) {
                options.scales.y2 = {
                    position: "right",
                    beginAtZero: true,
                    grid: { drawOnChartArea: false },
                    ticks: { callback: axisTick(kinds[1]) }
                };
            }
        } else {
            options.cutout = "62%";
        }

        return new Chart(canvas.getContext("2d"), {
            type: isDoughnut ? "doughnut" : (view.chart === "line" ? "line" : "bar"),
            data: { labels: view.labels, datasets: datasets },
            options: options,
            plugins: view.show_log ? [markersPlugin(view.dates)] : []
        });
    }

    if (typeof Chart !== "undefined") {
        document.querySelectorAll("[data-report-chart]").forEach(function (canvas) {
            const source = canvas.parentElement.querySelector("[data-chart-data]");

            try {
                charts.push(buildChart(canvas, JSON.parse(source.textContent)));
            } catch (error) {
                console.error("Gráfico do relatório", error);
            }
        });
    }

    /* Chips do log: ligam e desligam os marcadores de cada categoria. */
    document.querySelectorAll(".log-chip").forEach(function (chip) {
        chip.addEventListener("click", function () {
            const key = chip.dataset.category;
            const show = hiddenCategories.has(key);

            if (show) {
                hiddenCategories.delete(key);
            } else {
                hiddenCategories.add(key);
            }

            document.querySelectorAll('.log-chip[data-category="' + key + '"]')
                .forEach(function (same) {
                    same.setAttribute("aria-pressed", show ? "true" : "false");
                });

            charts.forEach(function (chart) { chart.update(); });
        });
    });

    /* O Chart.js não redimensiona sozinho na impressão: o canvas fica
       com a largura da tela e sai cortado no PDF. Antes de imprimir,
       a página assume a largura do A4 e cada gráfico é refeito nela. */
    if (charts.length) {
        window.addEventListener("beforeprint", function () {
            document.body.classList.add("is-printing");
            charts.forEach(function (chart) {
                const wrap = chart.canvas.parentElement;
                const style = getComputedStyle(wrap);
                const width = wrap.clientWidth
                    - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
                chart.resize(width, chart.canvas.clientHeight);
            });
        });

        window.addEventListener("afterprint", function () {
            document.body.classList.remove("is-printing");
            charts.forEach(function (chart) { chart.resize(); });
        });
    }

    /* Os ícones dos marcadores usam a fonte de ícones: redesenha
       quando ela terminar de carregar. */
    if (charts.length && document.fonts && document.fonts.load) {
        document.fonts.load("11px 'bootstrap-icons'").then(function () {
            charts.forEach(function (chart) { chart.update(); });
        });
    }


    /* --------------------------------------------------------
       AJUSTAR VALORES
       -------------------------------------------------------- */

    const adjustButton = document.getElementById("reportAdjust");
    const adjustBar = document.getElementById("reportAdjustBar");
    const adjustFields = document.querySelectorAll(".report-adjust-field");
    let initialAdjust = "";

    function readAdjustments() {
        const metrics = {};
        const texts = {};

        document.querySelectorAll("[data-adjust-metric]").forEach(function (input) {
            const value = input.value.trim();

            if (value !== "") {
                /* "1.234,56" -> "1234.56" */
                metrics[input.dataset.adjustMetric] = value
                    .replace(/\s|R\$|%|x$/gi, "")
                    .replace(/\.(?=\d{3}(\D|$))/g, "")
                    .replace(",", ".");
            }
        });

        document.querySelectorAll("[data-adjust-text]").forEach(function (area) {
            if (area.value.trim() !== area.dataset.original.trim()) {
                texts[area.dataset.adjustText] = area.value;
            }
        });

        return { metrics: metrics, texts: texts };
    }

    function setAdjusting(on) {
        page.classList.toggle("is-adjusting", on);
        adjustBar.hidden = !on;
        adjustButton.setAttribute("aria-pressed", on ? "true" : "false");

        adjustFields.forEach(function (field) {
            field.hidden = !on;
        });

        if (on) {
            initialAdjust = JSON.stringify(readAdjustments());
            const first = document.querySelector("[data-adjust-metric]");
            if (first) first.focus();
        }
    }

    function hasUnsaved() {
        return page.classList.contains("is-adjusting") &&
            JSON.stringify(readAdjustments()) !== initialAdjust;
    }

    if (adjustButton) {
        adjustButton.addEventListener("click", function () {
            setAdjusting(!page.classList.contains("is-adjusting"));
        });

        /* A mesma métrica em dois cartões: os campos andam juntos. */
        document.querySelectorAll("[data-adjust-metric]").forEach(function (input) {
            input.addEventListener("input", function () {
                document.querySelectorAll(
                    '[data-adjust-metric="' + input.dataset.adjustMetric + '"]'
                ).forEach(function (other) {
                    if (other !== input) other.value = input.value;
                });
            });
        });

        document.getElementById("reportAdjustCancel").addEventListener("click", function () {
            if (hasUnsaved() && !confirm("Descartar os ajustes que ainda não foram salvos?")) {
                return;
            }

            window.location.reload();
        });

        document.getElementById("reportAdjustSave").addEventListener("click", function () {
            const save = this;
            const adjustments = readAdjustments();

            /* Os ajustes salvos antes e que continuam nos campos. */
            save.disabled = true;
            errorBox.hidden = true;

            fetch(page.dataset.adjustUrl, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    "X-Requested-With": "fetch"
                },
                body: JSON.stringify({
                    since: page.dataset.since,
                    until: page.dataset.until,
                    overrides: adjustments
                })
            })
                .then(function (response) {
                    return response.json().catch(function () {
                        return { success: false };
                    });
                })
                .then(function (data) {
                    if (!data.success) {
                        throw new Error(data.error || "Não foi possível salvar os ajustes.");
                    }

                    initialAdjust = JSON.stringify(adjustments);
                    window.location.reload();
                })
                .catch(function (error) {
                    showError(error.message);
                    save.disabled = false;
                });
        });

        window.addEventListener("beforeunload", function (event) {
            if (hasUnsaved()) {
                event.preventDefault();
                event.returnValue = "";
            }
        });
    }


    /* --------------------------------------------------------
       BAIXAR PDF
       O navegador gera o PDF da própria página (gráficos, imagens e
       ajustes exatamente como aparecem). O nome do arquivo vem do
       título da página.
       -------------------------------------------------------- */

    const pdfButton = document.getElementById("reportPdf");

    if (pdfButton) {
        pdfButton.addEventListener("click", function () {
            if (hasUnsaved()) {
                alert("Salve ou cancele os ajustes antes de baixar o PDF.");
                return;
            }

            if (page.classList.contains("is-adjusting")) {
                setAdjusting(false);
            }

            const originalTitle = document.title;

            document.title = page.dataset.pdfName;

            window.addEventListener("afterprint", function restore() {
                document.title = originalTitle;
                window.removeEventListener("afterprint", restore);
            });

            window.print();
        });
    }
});
