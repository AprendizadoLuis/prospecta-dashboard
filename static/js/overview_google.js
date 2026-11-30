/* Aba Google Ads do Overview (templates/overview_google.html).

   A tela abre com os números do banco. Aqui ficam a atualização com o
   Google Ads, os períodos rápidos, a ordenação, os filtros, a seleção
   de contas (que refaz os cards do topo) e a escolha de colunas. */
(function () {
    'use strict';

    function number(value) {
        const parsed = parseFloat(value);
        return Number.isFinite(parsed) ? parsed : 0;
    }

    function decimal(value, digits = 2) {
        return new Intl.NumberFormat('pt-BR', {
            minimumFractionDigits: digits,
            maximumFractionDigits: digits
        }).format(value);
    }

    /* Mesmos formatos de services/google_ads_metrics.py. Conversão pode
       ser fracionada (atribuição baseada em dados). */
    const FORMAT = {
        money: value => new Intl.NumberFormat('pt-BR', {
            style: 'currency',
            currency: 'BRL'
        }).format(value),
        count: value => {
            const rounded = Math.round(value * 100) / 100;
            return Number.isInteger(rounded) ? decimal(rounded, 0) : decimal(rounded);
        },
        pct: value => `${decimal(value)}%`
    };

    function ratio(numerator, denominator, factor = 1) {
        return denominator ? (numerator / denominator) * factor : 0;
    }

    /* ============================================================
       ATUALIZAÇÃO COM O GOOGLE ADS
       ============================================================ */

    (function setupSync() {
        const box = document.getElementById('overviewSync');
        if (!box) return;

        const button = document.getElementById('overviewSyncButton');
        const status = document.getElementById('overviewSyncStatus');
        const originalStatus = status.innerHTML;
        const AUTO_INTERVAL_MS = 5 * 60 * 1000;
        const FAILED = 'Não foi possível atualizar agora. Mostrando os últimos dados salvos.';

        function refresh(force) {
            button.disabled = true;
            box.classList.add('is-syncing');
            status.textContent = 'Atualizando dados do Google Ads…';

            fetch(box.dataset.endpoint, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Requested-With': 'fetch'
                },
                body: JSON.stringify({
                    since: box.dataset.since,
                    until: box.dataset.until,
                    force: force
                })
            })
                .then(response => response.json())
                .then(data => {
                    if (!data.success) throw new Error(data.error || 'erro');

                    /* Algo novo no banco: recarrega para mostrar. */
                    if (data.synced > 0 || data.skipped > 0) {
                        window.location.reload();
                        return;
                    }

                    status.innerHTML = originalStatus;
                    if (data.errors > 0) status.textContent = FAILED;
                })
                .catch(() => {
                    status.textContent = FAILED;
                })
                .finally(() => {
                    button.disabled = false;
                    box.classList.remove('is-syncing');
                });
        }

        button.addEventListener('click', () => refresh(true));

        /* Dados com mais de 1 hora: atualiza sozinho, no máximo uma vez a
           cada 5 minutos por período, para uma falha do Google não virar
           um ciclo de recarregamentos. */
        if (box.dataset.stale !== 'true') return;

        const key = `googleOverviewRefresh:${box.dataset.since}:${box.dataset.until}`;
        let last = 0;

        try {
            last = Number(sessionStorage.getItem(key)) || 0;
        } catch (error) { /* armazenamento indisponível */ }

        if (Date.now() - last > AUTO_INTERVAL_MS) {
            try {
                sessionStorage.setItem(key, String(Date.now()));
            } catch (error) { /* armazenamento indisponível */ }

            refresh(false);
        }
    })();

    /* ============================================================
       PERÍODOS RÁPIDOS
       ============================================================ */

    (function setupPeriod() {
        const sinceInput = document.getElementById('since');
        const untilInput = document.getElementById('until');
        const dateForm = document.getElementById('dateForm');
        const presets = document.querySelectorAll('.overview-preset');

        if (!sinceInput || !untilInput || !dateForm) return;

        function formatDate(date) {
            return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
        }

        presets.forEach(button => button.addEventListener('click', () => {
            const end = new Date();
            const start = new Date(end);
            start.setDate(end.getDate() - (Number(button.dataset.days) - 1));
            sinceInput.value = formatDate(start);
            untilInput.value = formatDate(end);
            dateForm.submit();
        }));

        if (sinceInput.value && untilInput.value) {
            const start = new Date(`${sinceInput.value}T00:00:00`);
            const end = new Date(`${untilInput.value}T00:00:00`);
            const days = Math.round((end - start) / 86400000) + 1;
            presets.forEach(button => button.classList.toggle('active', Number(button.dataset.days) === days));
        }
    })();

    /* ============================================================
       TABELA
       ============================================================ */

    const table = document.getElementById('clientTable');
    if (!table) return;

    const tbody = table.querySelector('tbody');

    /* Só as linhas das contas: as das campanhas ("Detalhar") andam junto
       com a conta delas (static/js/overview_campaigns.js). */
    const rows = Array.from(tbody.querySelectorAll('tr.client-row'));
    const selectors = rows.map(row => row.querySelector('.client-selector'));

    function appendRow(row) {
        tbody.appendChild(row);
        OverviewCampaigns.place(row);
    }

    /* ---------------- Ordenação ---------------- */

    let currentSort = null;
    let currentDirection = null;

    function rowValue(row, column) {
        const cell = row.querySelector(`[data-sort-field="${CSS.escape(column)}"]`);
        if (!cell) return 0;
        if (column === 'name') return (cell.dataset.sortValue || '').toLowerCase().trim();
        return number(cell.dataset.sortValue);
    }

    function updateSortIcons() {
        table.querySelectorAll('th.sortable').forEach(th => th.classList.remove('sort-active', 'sort-asc', 'sort-desc'));
        if (!currentSort) return;
        const active = Array.from(table.querySelectorAll('th.sortable')).find(th => th.dataset.sort === currentSort);
        if (active) active.classList.add('sort-active', currentDirection === 'asc' ? 'sort-asc' : 'sort-desc');
    }

    /* Clique: maior primeiro, depois menor primeiro, depois a ordem original. */
    function sortTable(column) {
        if (currentSort === column && currentDirection === 'asc') {
            currentSort = null;
            currentDirection = null;
            rows.forEach(appendRow);
            updateSortIcons();
            return;
        }

        currentDirection = currentSort === column ? 'asc' : 'desc';
        currentSort = column;

        const sorted = rows.slice().sort((a, b) => {
            const va = rowValue(a, column);
            const vb = rowValue(b, column);

            if (typeof va === 'string') {
                return currentDirection === 'asc' ? va.localeCompare(vb, 'pt-BR') : vb.localeCompare(va, 'pt-BR');
            }

            return currentDirection === 'asc' ? va - vb : vb - va;
        });

        sorted.forEach(appendRow);
        updateSortIcons();
    }

    table.querySelectorAll('th.sortable').forEach(
        th => th.addEventListener('click', () => sortTable(th.dataset.sort))
    );

    /* ---------------- Seleção e cards do topo ---------------- */

    const selectAll = document.getElementById('selectAllClients');
    const selectionCount = document.getElementById('selectionCount');
    const selectionClear = document.getElementById('selectionClear');

    /* Mesma conta de services/google_ads_metrics.summarize. */
    function summarize(selected, period) {
        const sum = field => selected.reduce((total, row) => total + number(row.dataset[period + field]), 0);

        const cost = sum('Cost');
        const impressions = sum('Impressions');
        const clicks = sum('Clicks');
        const conversions = sum('Conversions');

        return {
            cost: cost,
            conversions: conversions,
            cost_per_conversion: ratio(cost, conversions),
            ctr: ratio(clicks, impressions, 100),
            cpc: ratio(cost, clicks)
        };
    }

    function updateCards(selected) {
        const current = summarize(selected, 'current');
        const previous = summarize(selected, 'previous');

        document.querySelectorAll('[data-card]').forEach(card => {
            const key = card.dataset.card;
            const format = FORMAT[card.dataset.kind];
            const higherIsBetter = card.dataset.higherIsBetter === 'true';
            const pill = card.querySelector('[data-role="change"]');
            const text = card.querySelector('[data-role="change-text"]');

            card.querySelector('[data-role="value"]').textContent = format(current[key]);
            card.querySelector('[data-role="previous"]').textContent = format(previous[key]);

            pill.classList.remove('positive', 'negative', 'neutral');

            if (!previous[key]) {
                pill.textContent = 'Sem comparativo';
                pill.classList.add('neutral');
                text.textContent = '';
                return;
            }

            const change = ((current[key] - previous[key]) / previous[key]) * 100;
            const good = higherIsBetter ? change >= 0 : change <= 0;

            pill.textContent = `${change >= 0 ? '↑' : '↓'} ${decimal(Math.abs(change), 1)}%`;
            pill.classList.add(good ? 'positive' : 'negative');

            if (higherIsBetter) text.textContent = 'vs. período anterior';
            else text.textContent = good ? 'melhor que antes' : 'pior que antes';
        });
    }

    function calculateSelection() {
        const selected = rows.filter((row, index) => selectors[index].checked);
        const count = selected.length;
        const total = rows.length;

        updateCards(selected);

        if (count === 0) {
            selectionCount.textContent = 'Nenhuma conta selecionada';
        } else if (count === total) {
            selectionCount.textContent = `${total} ${total === 1 ? 'conta selecionada' : 'contas selecionadas'}`;
        } else {
            selectionCount.textContent = `${count} de ${total} selecionadas`;
        }

        selectionClear.disabled = count === 0;
        selectAll.checked = count === total && total > 0;
        selectAll.indeterminate = count > 0 && count < total;

        rows.forEach((row, index) => row.classList.toggle('client-selected', selectors[index].checked));
    }

    selectors.forEach(check => check.addEventListener('change', calculateSelection));

    selectAll.addEventListener('change', () => {
        selectors.forEach(check => { check.checked = selectAll.checked; });
        calculateSelection();
    });

    selectionClear.addEventListener('click', () => {
        selectors.forEach(check => { check.checked = false; });
        calculateSelection();
    });

    /* ---------------- Filtros (gestor e busca) ---------------- */

    const gestorFilter = document.getElementById('gestorFilter');
    const search = document.getElementById('search');

    /* Conta escondida pelo filtro sai também da soma dos cards. */
    function applyFilters() {
        const gestorId = gestorFilter.value;
        const term = search.value.toLowerCase().trim();

        rows.forEach((row, index) => {
            const visible = (!gestorId || row.dataset.responsibleUserId === gestorId)
                && (!term || row.textContent.toLowerCase().includes(term));

            row.style.display = visible ? '' : 'none';
            OverviewCampaigns.setVisible(row, visible);
            selectors[index].checked = visible;
        });

        calculateSelection();
    }

    gestorFilter.addEventListener('change', applyFilters);
    search.addEventListener('input', applyFilters);

    calculateSelection();

    /* ============================================================
       COLUNAS
       ============================================================ */

    const STORAGE_KEY = 'prospecta_google_columns';
    const columnsButton = document.getElementById('columnsButton');
    const columnsMenu = document.getElementById('columnsMenu');
    const checks = Array.from(columnsMenu.querySelectorAll('.column-option input'));

    /* Células de cada coluna. O nome de uma ação de conversão pode ter
       qualquer caractere, então não se monta seletor com ele. */
    const columnCells = {};

    function collectCells(root) {
        root.querySelectorAll('[data-column]').forEach(element => {
            const key = element.dataset.column;
            (columnCells[key] = columnCells[key] || []).push(element);
        });
    }

    collectCells(table);

    function applyColumns(save) {
        checks.forEach(check => {
            (columnCells[check.dataset.column] || []).forEach(element => {
                element.style.display = check.checked ? '' : 'none';
            });
        });

        if (!save) return;

        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(
                Object.fromEntries(checks.map(check => [check.dataset.column, check.checked]))
            ));
        } catch (error) { /* armazenamento indisponível */ }
    }

    try {
        const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');

        if (saved) {
            checks.forEach(check => {
                if (Object.prototype.hasOwnProperty.call(saved, check.dataset.column)) {
                    check.checked = saved[check.dataset.column];
                }
            });
        }
    } catch (error) { /* configuração inválida ou armazenamento indisponível */ }

    applyColumns(false);

    checks.forEach(check => check.addEventListener('change', () => applyColumns(true)));

    document.getElementById('columnsReset').addEventListener('click', () => {
        try {
            localStorage.removeItem(STORAGE_KEY);
        } catch (error) { /* armazenamento indisponível */ }

        checks.forEach(check => { check.checked = check.dataset.default === 'true'; });
        applyColumns(false);
    });

    columnsButton.addEventListener('click', event => {
        event.stopPropagation();
        columnsMenu.classList.toggle('open');
    });

    /* ============================================================
       DETALHAR (campanhas de cada conta)
       ============================================================ */

    OverviewCampaigns.setup({
        table: table,
        /* As colunas de métrica que a tabela tem, na ordem dela. */
        columns: () => Array.from(table.querySelectorAll('thead th[data-column]'))
            .map(th => th.dataset.column)
            .filter(key => key !== 'kpi'),
        /* As células novas entram na escolha de colunas, já aplicada. */
        onInsert: newRows => {
            newRows.forEach(collectCells);
            applyColumns(false);
        }
    });

    document.addEventListener('click', event => {
        if (!columnsMenu.contains(event.target) && !columnsButton.contains(event.target)) {
            columnsMenu.classList.remove('open');
        }
    });

    /* Busca no menu: esconde também o título do grupo sem nenhuma
       métrica que combine. */
    const columnsSearch = document.getElementById('columnsSearch');
    const columnsEmpty = document.getElementById('columnsEmpty');
    const options = Array.from(columnsMenu.querySelectorAll('.column-option'));
    const groups = Array.from(columnsMenu.querySelectorAll('.columns-menu-group'));

    columnsSearch.addEventListener('input', () => {
        const term = columnsSearch.value.toLowerCase().trim();
        let found = 0;

        options.forEach(option => {
            const match = !term || option.textContent.toLowerCase().includes(term);
            option.hidden = !match;
            if (match) found += 1;
        });

        groups.forEach(group => {
            let next = group.nextElementSibling;
            let anyVisible = false;

            while (next && next.classList.contains('column-option')) {
                if (!next.hidden) anyVisible = true;
                next = next.nextElementSibling;
            }

            group.hidden = !anyVisible;
        });

        columnsEmpty.hidden = found > 0;
    });
})();
