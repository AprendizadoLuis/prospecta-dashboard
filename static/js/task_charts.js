/* ============================================================
   PAINEL DE GESTORES - gráficos e comportamentos de tela

   Os números chegam prontos do servidor (task_metrics_service.py).
   Aqui só se desenha: nenhuma métrica é calculada no navegador.
   ============================================================ */

(function () {

    /* Paleta categórica validada para daltonismo, em ordem fixa.
       A cor acompanha a entidade (gestor ou tipo de tarefa), nunca a
       posição no ranking: filtrar não repinta quem continua na tela. */
    const SERIES = [
        "#2a78d6", "#eb6834", "#1baf7a", "#eda100",
        "#e87ba4", "#008300", "#6250d6", "#e34948"
    ];

    const NEUTRAL = "#c3cbd9";
    const SURFACE = "#ffffff";
    const INK = "#102b63";
    const MUTED = "#7887a1";
    const GRID = "#edf1f7";

    function seriesColor(slot) {
        return slot !== null && slot !== undefined && slot < SERIES.length
            ? SERIES[slot]
            : "#898781";
    }

    function hours(value) {
        return value.toLocaleString("pt-BR", { maximumFractionDigits: 2 }) + " h";
    }

    /* Troca o skeleton pelo gráfico, ou por uma mensagem quando não há
       dados ou a biblioteca não carregou. */
    function mount(container, hasData, height) {
        const skeleton = container.querySelector(".chart-skeleton");
        const canvas = container.querySelector("canvas");

        function message(text) {
            if (skeleton) {
                skeleton.remove();
            }

            canvas.remove();

            const note = document.createElement("p");
            note.className = "panel-chart-message";
            note.textContent = text;
            container.appendChild(note);
        }

        if (typeof Chart === "undefined") {
            message("Não foi possível carregar o gráfico. Os números continuam disponíveis nas tabelas.");
            return null;
        }

        if (!hasData) {
            message("Sem dados para os filtros selecionados.");
            return null;
        }

        if (skeleton) {
            skeleton.remove();
        }

        container.style.height = height + "px";

        return canvas;
    }

    function baseOptions() {
        return {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: {
                    position: "bottom",
                    align: "start",
                    labels: {
                        color: INK,
                        boxWidth: 10,
                        boxHeight: 10,
                        usePointStyle: true,
                        padding: 16,
                        font: { size: 12 }
                    }
                },
                tooltip: {
                    backgroundColor: INK,
                    padding: 10,
                    titleFont: { size: 12 },
                    bodyFont: { size: 12 }
                }
            }
        };
    }

    function axis(extra) {
        return Object.assign({
            grid: { color: GRID, drawTicks: false },
            border: { display: false },
            ticks: { color: MUTED, padding: 8, font: { size: 11 } }
        }, extra || {});
    }

    function categoryAxis(extra) {
        return Object.assign({
            grid: { display: false },
            border: { color: "#dce4f0" },
            ticks: { color: INK, padding: 8, font: { size: 12 } }
        }, extra || {});
    }


    /* ---------------- Capacidade x Carga ---------------- */

    function capacity(container, data) {
        const canvas = mount(
            container,
            data.gestores.length > 0,
            Math.max(200, data.gestores.length * 58 + 70)
        );

        if (!canvas) {
            return;
        }

        const options = baseOptions();

        options.indexAxis = "y";
        options.scales = {
            x: axis({
                beginAtZero: true,
                ticks: {
                    color: MUTED,
                    padding: 8,
                    font: { size: 11 },
                    callback: function (value) { return value + " h"; }
                }
            }),
            y: categoryAxis()
        };
        options.plugins.tooltip.callbacks = {
            label: function (item) {
                return item.dataset.label + ": " + hours(item.parsed.x);
            }
        };

        new Chart(canvas, {
            type: "bar",
            data: {
                labels: data.gestores,
                datasets: [
                    {
                        label: "Carga da semana",
                        data: data.load,
                        backgroundColor: SERIES[0],
                        borderRadius: 4,
                        borderSkipped: "start",
                        maxBarThickness: 16
                    },
                    {
                        label: "Capacidade semanal",
                        data: data.capacity,
                        backgroundColor: NEUTRAL,
                        borderRadius: 4,
                        borderSkipped: "start",
                        maxBarThickness: 16
                    }
                ]
            },
            options: options
        });
    }


    /* ---------------- Concluídas por semana ---------------- */

    function weekly(container, data) {
        const hasData = data.series.some(function (serie) {
            return serie.data.some(function (value) { return value > 0; });
        });

        const canvas = mount(container, hasData, 300);

        if (!canvas) {
            return;
        }

        const options = baseOptions();

        options.scales = {
            x: categoryAxis({ ticks: { color: MUTED, padding: 8, font: { size: 11 } } }),
            y: axis({ beginAtZero: true, ticks: { color: MUTED, padding: 8, precision: 0, font: { size: 11 } } })
        };
        options.plugins.tooltip.callbacks = {
            title: function (items) { return "Semana de " + items[0].label; }
        };

        new Chart(canvas, {
            type: "line",
            data: {
                labels: data.weeks,
                datasets: data.series.map(function (serie) {
                    const color = seriesColor(serie.color_slot);

                    return {
                        label: serie.name,
                        data: serie.data,
                        borderColor: color,
                        backgroundColor: color,
                        borderWidth: 2,
                        tension: 0,
                        pointRadius: 4,
                        pointHoverRadius: 6,
                        pointBorderColor: SURFACE,
                        pointBorderWidth: 2
                    };
                })
            },
            options: options
        });
    }


    /* ---------------- Horas por tipo de tarefa ---------------- */

    function byType(container, data) {
        const canvas = mount(
            container,
            data.series.length > 0 && data.gestores.length > 0,
            Math.max(200, data.gestores.length * 46 + 90)
        );

        if (!canvas) {
            return;
        }

        const options = baseOptions();

        options.indexAxis = "y";
        options.scales = {
            x: axis({
                stacked: true,
                beginAtZero: true,
                ticks: {
                    color: MUTED,
                    padding: 8,
                    font: { size: 11 },
                    callback: function (value) { return value + " h"; }
                }
            }),
            y: categoryAxis({ stacked: true })
        };
        options.plugins.tooltip.callbacks = {
            label: function (item) {
                return item.dataset.label + ": " + hours(item.parsed.x);
            }
        };
        options.plugins.tooltip.filter = function (item) {
            return item.parsed.x > 0;
        };

        new Chart(canvas, {
            type: "bar",
            data: {
                labels: data.gestores,
                datasets: data.series.map(function (serie) {
                    return {
                        label: serie.label,
                        data: serie.data,
                        backgroundColor: seriesColor(serie.color_slot),
                        /* Separação entre segmentos: 2px na cor do fundo. */
                        borderColor: SURFACE,
                        borderWidth: { left: 0, right: 2, top: 0, bottom: 0 },
                        borderSkipped: false,
                        maxBarThickness: 22
                    };
                })
            },
            options: options
        });
    }


    /* ---------------- Carga dia a dia (visão do gestor) ---------------- */

    /* Linha de referência da capacidade diária. */
    const capacityLine = {
        id: "capacityLine",
        afterDatasetsDraw: function (chart, args, opts) {
            if (!opts.value) {
                return;
            }

            const y = chart.scales.y.getPixelForValue(opts.value);
            const area = chart.chartArea;
            const ctx = chart.ctx;

            ctx.save();
            ctx.strokeStyle = INK;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(area.left, y);
            ctx.lineTo(area.right, y);
            ctx.stroke();
            ctx.font = "600 11px system-ui, -apple-system, 'Segoe UI', sans-serif";
            ctx.textAlign = "right";
            ctx.textBaseline = "middle";

            /* Fundo na cor do card para o rótulo não se misturar às barras. */
            const width = ctx.measureText(opts.label).width;

            ctx.fillStyle = SURFACE;
            ctx.fillRect(area.right - width - 10, y - 9, width + 10, 18);

            ctx.fillStyle = INK;
            ctx.fillText(opts.label, area.right - 4, y);
            ctx.restore();
        }
    };

    function daily(container, data) {
        const hasData = data.hours.some(function (value) { return value > 0; });

        const canvas = mount(container, hasData, 280);

        if (!canvas) {
            return;
        }

        const options = baseOptions();

        options.plugins.legend = { display: false };
        options.plugins.capacityLine = {
            value: data.daily_capacity,
            label: "Capacidade por dia útil: " + hours(data.daily_capacity)
        };
        options.plugins.tooltip.callbacks = {
            label: function (item) { return "Horas estimadas: " + hours(item.parsed.y); }
        };
        options.scales = {
            x: categoryAxis({ ticks: { color: MUTED, padding: 8, font: { size: 11 } } }),
            y: axis({
                beginAtZero: true,
                suggestedMax: data.daily_capacity * 1.25,
                ticks: {
                    color: MUTED,
                    padding: 8,
                    font: { size: 11 },
                    callback: function (value) { return value + " h"; }
                }
            })
        };

        new Chart(canvas, {
            type: "bar",
            data: {
                labels: data.labels,
                datasets: [{
                    label: "Horas estimadas",
                    data: data.hours,
                    backgroundColor: SERIES[0],
                    borderRadius: 4,
                    borderSkipped: "bottom",
                    maxBarThickness: 24
                }]
            },
            options: options,
            plugins: [capacityLine]
        });
    }

    window.PanelCharts = {
        capacity: capacity,
        weekly: weekly,
        byType: byType,
        daily: daily
    };


    /* ============================================================
       COMPORTAMENTOS DE TELA
       ============================================================ */

    /* Dropdown com checkboxes: mostra no botão o que está selecionado. */
    function initMultiSelects() {
        document.querySelectorAll("[data-multi]").forEach(function (group) {
            const button = group.querySelector("button");
            const boxes = group.querySelectorAll('input[type="checkbox"]');

            function refresh() {
                const checked = Array.prototype.filter.call(boxes, function (box) {
                    return box.checked;
                });

                if (checked.length === 0) {
                    button.textContent = group.dataset.allLabel;
                } else if (checked.length === 1) {
                    button.textContent = checked[0].parentElement.textContent.trim();
                } else {
                    button.textContent = checked.length + " selecionados";
                }
            }

            boxes.forEach(function (box) {
                box.addEventListener("change", refresh);
            });

            refresh();
        });
    }

    /* O filtro de gestor restringe o de cliente: com gestores marcados,
       a lista mostra só os clientes deles. Cliente marcado que sai da
       lista é desmarcado, para não filtrar por algo que não se vê. */
    function linkGestoresToClients(gestoresId, clientsId) {
        const gestores = document.getElementById(gestoresId);
        const clients = document.getElementById(clientsId);

        if (!gestores || !clients) {
            return;
        }

        const gestorBoxes = gestores.querySelectorAll('input[type="checkbox"]');
        const clientItems = clients.querySelectorAll("[data-manager-id]");

        function sync() {
            const selected = Array.prototype.filter
                .call(gestorBoxes, function (box) { return box.checked; })
                .map(function (box) { return box.value; });

            clientItems.forEach(function (item) {
                const visible =
                    selected.length === 0 ||
                    selected.indexOf(item.dataset.managerId) !== -1;

                item.hidden = !visible;

                if (!visible) {
                    item.querySelector("input").checked = false;
                }
            });

            /* Atualiza o texto do botão de clientes. */
            if (clientItems.length) {
                clientItems[0]
                    .querySelector("input")
                    .dispatchEvent(new Event("change"));
            }
        }

        gestorBoxes.forEach(function (box) {
            box.addEventListener("change", sync);
        });

        sync();
    }

    /* Ordenação por coluna. Os valores vêm do servidor em data-value. */
    function initSortableTables() {
        document.querySelectorAll("table[data-sortable]").forEach(function (table) {
            const headers = table.querySelectorAll("th[data-sort]");
            const body = table.tBodies[0];

            headers.forEach(function (header, index) {
                header.tabIndex = 0;
                header.setAttribute("role", "button");

                function sort() {
                    const numeric = header.dataset.sort === "number";
                    const ascending = header.getAttribute("aria-sort") === "descending";

                    headers.forEach(function (other) {
                        other.removeAttribute("aria-sort");
                    });

                    header.setAttribute("aria-sort", ascending ? "ascending" : "descending");

                    const rows = Array.prototype.slice.call(body.rows);

                    rows.sort(function (a, b) {
                        const left = a.cells[index].dataset.value;
                        const right = b.cells[index].dataset.value;

                        const result = numeric
                            ? parseFloat(left) - parseFloat(right)
                            : left.localeCompare(right, "pt-BR");

                        return ascending ? result : -result;
                    });

                    rows.forEach(function (row) {
                        body.appendChild(row);
                    });
                }

                header.addEventListener("click", sort);

                header.addEventListener("keydown", function (event) {
                    if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        sort();
                    }
                });
            });
        });
    }

    /* Mostra as datas somente no período personalizado. */
    function initCustomPeriod(selectId, fieldsSelector) {
        const select = document.getElementById(selectId);

        if (!select) {
            return;
        }

        function refresh() {
            const custom = select.value === "custom";

            document.querySelectorAll(fieldsSelector).forEach(function (field) {
                field.hidden = !custom;

                field.querySelectorAll("input").forEach(function (input) {
                    input.disabled = !custom;
                });
            });
        }

        select.addEventListener("change", refresh);
        refresh();
    }

    window.PanelUI = {
        initMultiSelects: initMultiSelects,
        linkGestoresToClients: linkGestoresToClients,
        initSortableTables: initSortableTables,
        initCustomPeriod: initCustomPeriod
    };

})();
