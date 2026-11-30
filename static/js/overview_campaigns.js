/* Botão "Detalhar" do Overview (abas Meta e Google Ads): mostra as
   campanhas da conta logo abaixo da linha dela, com as mesmas colunas.

   As campanhas são buscadas na hora, só quando alguém pede, e ficam
   guardadas enquanto a página estiver aberta. Cada aba avisa este
   módulo quando reordena ou filtra a tabela (place e setVisible), para
   as campanhas continuarem embaixo da conta certa. */
window.OverviewCampaigns = (function () {
    'use strict';

    const FAILED = 'Não foi possível buscar as campanhas agora. Clique em Detalhar para tentar de novo.';

    /* linha da conta -> linhas das campanhas (ou da mensagem) */
    const detailRows = new WeakMap();

    function rowsOf(row) {
        return detailRows.get(row) || [];
    }

    function isOpen(row) {
        return row.classList.contains('is-expanded');
    }

    /* Depois de reordenar a tabela: as campanhas voltam para baixo da conta. */
    function place(row) {
        let anchor = row;

        rowsOf(row).forEach(detail => {
            anchor.after(detail);
            anchor = detail;
        });
    }

    /* Conta escondida pelo filtro esconde também as campanhas dela. */
    function setVisible(row, visible) {
        rowsOf(row).forEach(detail => {
            detail.style.display = visible && isOpen(row) ? '' : 'none';
        });
    }

    function setup(options) {
        const table = options.table;
        const tbody = table.querySelector('tbody');

        function setRows(row, rows) {
            rowsOf(row).forEach(detail => detail.remove());
            detailRows.set(row, rows);
            place(row);
            setVisible(row, row.style.display !== 'none');
        }

        /* Carregando, nenhuma campanha ou erro: uma linha só, de ponta a ponta. */
        function message(row, text, kind) {
            const tr = document.createElement('tr');
            const td = document.createElement('td');

            tr.className = `campaign-row campaign-message campaign-message-${kind}`;
            td.colSpan = table.querySelectorAll('thead th').length;
            td.textContent = text;

            tr.appendChild(td);
            setRows(row, [tr]);
        }

        function load(row, button) {
            button.disabled = true;
            message(row, 'Buscando as campanhas…', 'loading');

            fetch(table.dataset.campaignsEndpoint, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Requested-With': 'fetch'
                },
                body: JSON.stringify({
                    account_id: row.dataset.accountId,
                    client_id: row.dataset.clientId,
                    since: table.dataset.since,
                    until: table.dataset.until,
                    columns: options.columns()
                })
            })
                .then(response => response.json())
                .then(data => {
                    if (!data.success) {
                        message(row, data.error || FAILED, 'error');
                        return;
                    }

                    row.dataset.campaignsLoaded = 'true';

                    if (!data.count) {
                        message(row, 'Nenhuma campanha veiculou neste período.', 'empty');
                        return;
                    }

                    const template = document.createElement('template');
                    template.innerHTML = data.html;

                    const rows = Array.from(template.content.querySelectorAll('tr'));
                    options.onInsert(rows);
                    setRows(row, rows);
                })
                .catch(() => message(row, FAILED, 'error'))
                .finally(() => {
                    button.disabled = false;
                });
        }

        function toggle(row, button) {
            const open = !isOpen(row);

            row.classList.toggle('is-expanded', open);
            button.setAttribute('aria-expanded', String(open));
            button.querySelector('[data-role="label"]').textContent = open ? 'Ocultar' : 'Detalhar';

            /* Erro não fica guardado: abrir de novo tenta outra vez. */
            if (open && row.dataset.campaignsLoaded !== 'true') {
                load(row, button);
                return;
            }

            setVisible(row, row.style.display !== 'none');
        }

        tbody.addEventListener('click', event => {
            const button = event.target.closest('.campaigns-toggle');
            if (!button || button.disabled) return;

            toggle(button.closest('tr'), button);
        });
    }

    return { setup: setup, place: place, setVisible: setVisible };
})();
