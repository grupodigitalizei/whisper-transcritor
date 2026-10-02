# Plano — páginas separadas + Envio com Base de Conhecimento

Planejado com Opus 5.5, executado por agentes Sonnet 5.5, em etapas com commit
por etapa na branch `feat/paginas-exec` (worktree
`~/Projects/pessoal/whisper-transcritor-exec`).

## Decisões do usuário (fixas)

1. **Divisão:** HTML + JS por página. Cada tela tem rota própria e seu `.js`;
   o que é comum vai para `static/js/common.js`.
2. **Envio:** página de envio para o próprio admin usar de qualquer lugar
   (celular, fora de casa), protegida pela senha de admin. Não mexe na Área
   Pública da equipe.
3. **Base de conhecimento:** arquivos `.md` por pasta.
4. **Rotina:** tarefa agendada do Claude neste Mac (lê as transcrições novas de
   cada pasta e atualiza a base).

## Decisões de execução (tomadas pelo planejador; reversíveis)

- Templates Jinja2 (já instalado): `templates/layout.html` mais
  `templates/pages/<id>.html`.
- Scripts clássicos com `defer`. **Sem** ES modules, sem IIFE e sem
  `'use strict'`, porque há cerca de 150 handlers inline que chamam funções
  globais.
- Rotas: `/transcricoes`, `/publicas` (admin), `/biblioteca`, `/download`,
  `/assinaturas` (admin), `/redes-sociais` (admin), `/armazenamento` (admin),
  `/comprimir` (admin), `/enviar` (admin, nova).
- Equipe que acessa uma página admin-only recebe 303 para `/transcricoes`. As
  APIs continuam respondendo 403.
- `/` redireciona com 303 para `/transcricoes`, preservando a query.
  `?vis=public` vai para `/publicas`.
- `reset-stale`: chamar no máximo uma vez por sessão do navegador (flag
  `wt:reset-stale` em sessionStorage).
- A busca do topo e o breadcrumb ficam só em transcricoes e publicas. A árvore
  de pastas aparece em todas as telas; fora de transcrições, clicar numa pasta
  navega para `/transcricoes?pasta=`.
- Retomar a coleta social em andamento: guardar o `job_id` em sessionStorage.
  Isso entra na E11.

---

## PARTE A — Divisão em páginas

O plano detalhado (inventário por linha, fluxos entre telas, testes que leem o
front e riscos) está na **seção “Plano detalhado A”** abaixo. As regras que todo
executor segue:

- **Mover, não reescrever:** cortar e colar faixas de código com script (Python),
  conferindo que nenhuma linha some ou duplica.
- O mesmo nome de `let`/`const`/`function` de topo **não pode** existir em dois
  arquivos JS carregados na mesma página.
- Todo `onclick="fn(...)"` precisa resolver para uma função global carregada
  naquela página. O teste `tests/test_paginas.py` garante isso.
- Toda etapa termina com:
  - `/Users/jonathassilva/Projects/pessoal/whisper-transcritor/venv/bin/python -m pytest tests/ -q`
    verde;
  - para cada `.js`, `node --check <arquivo>`;
  - checagem no navegador: servidor de teste com `./run-test-server.sh`
    (porta 7870, dados isolados em `./.whisper_data` da worktree, senha de
    teste em `.env.test`; nunca imprimir a senha no chat), aberto pelo Ego
    Browser (`ego-browser nodejs`, um único TaskSpace, `finish({keep: []})` no
    fim). Conferir o console sem erros e as ações da tela;
  - commit na branch `feat/paginas-exec` com mensagem em português e a linha
    `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. **Sem push.**

Etapas (detalhes na seção A.6):

- E0 — rede de testes
- E1 — `common.js`
- E2 — ganchos de navegação
- E3 — templates no servidor
- E4 a E9 — armazenamento, comprimir, assinaturas, redes-sociais, download,
  biblioteca
- E10 — transcrições, públicas e fim do SPA
- E11 — limpeza

## PARTE B — Envio + Base de Conhecimento

### B1. Backend (`whisper-app.py` + `kb.py` novo)

- **Raiz da base:** `KB_DIR`, vindo da env `WHISPER_KB_DIR`. Padrão
  `~/Documents/Base de Conhecimento`, criado sob demanda.
- **Pastas que alimentam a base:** `DATA_DIR/kb_folders.json`, uma lista de
  caminhos de pasta do app.
- **APIs, todas admin-only** (usar o guard de admin que já existe):
  - `GET /api/kb/folders` devolve `[{folder, ativo, fontes, pendentes, ultima_atualizacao, kb_path}]`.
  - `POST /api/kb/folders` (`folder`, `ativo=true|false`) liga ou desliga uma
    pasta. A pasta é criada se não existir, via `_ensure_folder_tree`.
  - `GET /api/kb/{folder}/zip` baixa a base daquela pasta em ZIP. Validar o nome
    com `_validate_folder_name` e impedir path traversal.
- **`kb.py`** (módulo e CLI, puro, testável):
  - `exportar(app_data_dir, kb_dir)`: para cada pasta ativa, junta as
    transcrições com `status == "done"` do `history.json` cujo `folder` é a
    pasta ou uma subpasta dela.
    - Copia o `.md` do resultado (`RESULTS_DIR/<base>/<base>.md`) para
      `KB_DIR/<pasta>/fontes/<slug-do-nome>__<base>.md`. O `.md` já traz o
      link e as métricas de redes sociais.
    - Se o `.md` não existir, monta um a partir do `.txt`, com o mesmo formato
      de `_build_markdown_text`.
    - Mantém `KB_DIR/<pasta>/_estado.json` = `{"processadas": {base: completed_at}, "ultima_atualizacao": iso}`.
    - Escreve `KB_DIR/<pasta>/_pendentes.md`, com a lista das fontes ainda não
      processadas (caminho relativo, título, link de origem, data).
    - É idempotente.
  - `marcar_processado(kb_dir, pasta)`: move os pendentes para `processadas` e
    apaga o `_pendentes.md`.
  - CLI: `python kb.py exportar`, `python kb.py marcar <pasta>`,
    `python kb.py status` (este último em JSON).
- **Gancho de exportação:** ao terminar uma transcrição numa pasta ativa, chamar
  `kb.exportar` para aquela pasta. Precisa ser barato, em try/except, e nunca
  derrubar a transcrição. Assim as fontes já estão prontas quando a rotina rodar.

### B2. Página `/enviar` (admin, mobile-first, no padrão novo de páginas)

- Um campo para links (vários, um por linha) e um campo de arquivo, que aceita
  vários e usa a câmera ou os arquivos do celular.
- Pasta: seletor das pastas existentes ou criar nova. Checkbox **“Usar esta
  pasta na base de conhecimento”**, que chama `POST /api/kb/folders`.
- Modelo e idioma, com padrão `turbo`/`pt`.
- O envio reutiliza `/api/transcribe-batch` (links) e `/api/transcribe`
  (arquivos), com `folder`.
- Lista **“Envios recentes”**: itens das últimas 24 h, vindos de `/api/history`,
  com status e progresso.
- Painel **“Base de conhecimento”** por pasta ativa: fontes, pendentes, última
  atualização, botão para baixar o ZIP e o caminho no Mac.
- Layout de uma coluna em telas de até 480 px, botões grandes, sem rolagem
  horizontal.

### B3. Rotina do Claude

- `kb/ROTINA.md`, no repositório: o prompt da rotina, com os passos:
  1. Rodar `venv/bin/python kb.py exportar`.
  2. Para cada pasta com `_pendentes.md`, ler as fontes novas e atualizar a base
     daquela pasta:
     - `README.md`: visão geral, índice e o que mudou na última atualização;
     - `temas/<tema>.md`: um arquivo por tema, com o consolidado, citações curtas
       e link para a fonte;
     - `glossario.md`, `perguntas-e-respostas.md` e `fontes.md` (a lista das
       fontes com o link original e as métricas, quando houver).
  3. Nunca inventar: todo fato aponta para uma fonte em `fontes/`.
  4. Rodar `venv/bin/python kb.py marcar <pasta>`.
- A tarefa agendada local (scheduled-tasks) diária só é criada **com a
  aprovação explícita do usuário** (é configuração persistente).

### B4. Testes

- `tests/test_kb.py`: exportar (filtro por pasta e subpasta, só `done`,
  idempotência, pendentes, marcar), APIs (admin ok, equipe 403, traversal 400)
  e o ZIP.
- `tests/test_paginas.py`: incluir `/enviar`.

---

# Plano detalhado A (inventário e etapas)

# Plano: dividir o SPA do Whisper Transcritor em páginas (HTML + JS por tela)

Não editei nenhum arquivo. Estado atual: `./venv/bin/python -m pytest tests/ -q` dá **593 passed**. O servidor de desenvolvimento roda em `127.0.0.1:7860` (`whisper-app.py:5832`).

---

## 0. Decisões de arquitetura (recomendação)

- **O servidor monta cada página a partir de um layout base mais o fragmento da tela, usando Jinja2.** O Jinja2 3.1.6 já está no `requirements.txt` e no venv. O `index.html` não tem nenhum `{{`, `{%` ou `{#`, então não há conflito de sintaxe.
  - `templates/layout.html` tem os blocos `{% block content %}` (dentro de `.app-content`), `{% block modals %}` (depois de `</div><!-- /.app-shell -->`) e `{% block scripts %}`.
  - Cada `templates/pages/<id>.html` faz `{% extends "layout.html" %}`.
  - O menu lateral é escrito uma vez só, no layout, com um loop sobre uma lista Python de páginas. O servidor marca o item atual com `aria-current="page"`.
- **Rotas limpas:**

  | Rota | Tela | Quem acessa |
  |---|---|---|
  | `/transcricoes` | Transcrições | todos |
  | `/publicas` | Transcrições Públicas | só admin |
  | `/biblioteca` | Biblioteca de Mídia | todos |
  | `/download` | Download Avançado | todos (equipe também) |
  | `/assinaturas` | Assinaturas | só admin |
  | `/redes-sociais` | Redes Sociais | só admin |
  | `/armazenamento` | Armazenamento | só admin |
  | `/comprimir` | Comprimir Vídeo | só admin |

- **JS:** `static/js/common.js` mais `static/js/pages/<id>.js`, todos como **scripts clássicos com `defer`** (não ES modules).
  - Motivo: cerca de 150 handlers inline (`onclick=` no HTML e dentro de template strings do JS) chamam funções globais.
  - Em scripts clássicos, `let`/`const` de topo ficam no escopo léxico global compartilhado entre os arquivos. Funcionam entre arquivos e nos handlers inline.
  - **Regra crítica:** um mesmo nome de `let`/`const` declarado em dois arquivos dá SyntaxError e derruba a página inteira.
  - Chamadas de `common.js` para funções que só existem em uma página usam `typeof fn === 'function'`, o padrão que o código já usa (por exemplo `typeof loadMedia === 'function'`).
- **Boot:**
  - `common.js` define `const PAGE_ID = document.body.dataset.page` (o servidor renderiza `<body data-page="biblioteca">`) e `window.PAGE_INIT = null`.
  - Termina com `document.addEventListener('DOMContentLoaded', bootCommon)`.
  - Cada `pages/x.js` termina com `PAGE_INIT = async () => {...}`.
  - `bootCommon()` faz o que o `init()` atual faz (`app.js:64-89`): `loadSession` → `loadHistory` + `loadStats` + `loadFolders` → `resumeActivePolling` → `startAutoSync` → banners de admin → `await PAGE_INIT?.()` → `enhanceSelects()` → mostra o "flash toast".
  - Hoje o boot (`init(); enhanceSelects();`) está na **linha 4707**, no meio do arquivo, antes de vários `let`/`const` (`_mediaGruposAbertos` 5054, `_mediaRefreshIntervals` 5659, `_socialInited` 5727, `_subs` 6388, `_compressJobs` 6835). Isso só funciona porque `init()` é async. Mover o boot para o fim, em `DOMContentLoaded`, elimina o risco de TDZ.

---

## 1. Inventário

### 1a. index.html — blocos por destino

| Linhas | Bloco | Destino |
|---|---|---|
| 1-19 | head: script de tema, CSS | layout |
| 22-24 | skip-link, `.app-shell` | layout |
| 27-109 | sidebar global: nav 35-75, folder-sidebar 78-89, session-box 92-108 | layout (nav gerado por loop) |
| 111-131 | topbar: `page-title`, breadcrumb, busca `filterFiles`, CTA `openModal('file')` | layout (título vem do servidor; busca só em transcrições/públicas) |
| 133-161 | stats-row (`stat-count`, `stat-hours`, `stat-queue`) | layout (aparece em todas as telas, como hoje) |
| 163-189 | banners `cleanup-banner` e `ytdlp-outdated-banner` | layout |
| 192-372 | `card-transcriptions` (inclui `public-banner`, bulk-bar, filtros, queue-summary, tabela, empty-state) | `pages/transcricoes.html` (usado também por `/publicas`) |
| 374-482 | `card-media` | `pages/biblioteca.html` |
| 485-633 | `card-social` | `pages/redes-sociais.html` |
| 636-662 | `card-storage` | `pages/armazenamento.html` |
| 665-711 | `card-compress` | `pages/comprimir.html` |
| 714-846 | `card-subs` | `pages/assinaturas.html` |
| 849-1025 | `card-advanced` | `pages/download.html` |
| 1027-1029 | fecha app-content / app-main / app-shell | layout |
| 1032 | `sidebar-backdrop` | layout |
| 1035-1322 | modal de upload `#overlay` | layout (o CTA do topo e o arrastar-arquivo funcionam em qualquer tela) |
| 1324-1371 | viewer `#viewer-overlay` | bloco `modals` de transcricoes |
| 1374-1392 | `#dialog-overlay` | layout |
| 1394-1417 | `#folder-picker-overlay` | layout (usado por transcrições e biblioteca) |
| 1420-1434 | `#storage-preview-overlay` | bloco `modals` de armazenamento |
| 1436-1449 | `#extra-preview-overlay` | layout (usado por transcrições e biblioteca) |
| 1451-1581 | `#settings-overlay` | layout (botão Configurações no menu, em todas as telas) |
| 1584 | `#toast-area` | layout |
| 1587 | `<script src="/static/app.js">` | layout: common.js + bloco scripts |

**Regras do HTML:**
- Os cards perdem o `style="display:none;"` inline.
- Os ids dos cards ficam iguais: o `style.css` usa `#card-social` nas linhas 1536-1606.
- Todo modal fica **fora** do `.app-shell`. O focus-trap (`_lockBackground`, `app.js:287`) põe o shell como inert, e há testes que conferem isso.

### 1b. app.js → destino (faixas de linha)

**`common.js` (compartilhado):**
- 4-17: estado global. Ficam aqui `files`, `pendingFiles`, `_mediaFiles` (o folder picker usa via `_pickerItens` 958 e `_nomeCurto` 5037), `_autoSyncInterval`, `_syncFingerprint`, `_me`. Saem daqui: `selected` vai para transcricoes; `_mediaSelected` e `_mediaView` vão para biblioteca; `_viewerFile` e `_viewerData` vão para transcricoes.
- 24-59: `loadSession`, `doLogout`.
- 64-112: `init` (vira `bootCommon`), `resumeActivePolling`.
- 115-164: `_historyToFiles`, `_makeFingerprint`.
- 165-186: `_listState`, `loadHistory`. Precisa de guard: `renderFiles` só se `typeof renderFiles === 'function'`. Sempre chama `_renderQueueStat()`.
- 198-265: `startAutoSync`, `_autoSyncTick`, `loadStats`, `_renderLocalStats`. O ETA tick já é protegido pelo DOM (`#files-tbody`); a chamada a `_renderQueueSummary` precisa de guard.
- 270-341: focus trap (`attachFocusTrap`, `detachFocusTrap`, `_lockBackground`…).
- 353-632: dialogs (`showAlert`, `showConfirm`, `showPrompt`, `showMultiChoice`, `showChoice`, `_dialogCancel`…).
- 638-950: pastas e menu lateral: `loadFolders`, `_folderCountsForScope`, `_buildFolderTree`, `renderFolderTree`, `_renderFolder*`, `selectFolder`, `toggleFolderExpand`, `openSidebar`/`closeSidebar`, `folderMenu`, `promptCreateFolder`/`promptRenameFolder`/`promptDeleteFolder`. As duas últimas chamam `loadHistory`, que é seguro.
- 953-992: folder picker (`openFolderPicker`, `closeFolderPicker`).
- 999-1064: configurações (`openSettings`, `closeSettings`, `saveSettings`).
- 1074-1097: `_syncPublicBanner` (com guard de elemento; `#public-banner` só existe em transcricoes) e `_applyVisibility` (usado por transcrições e biblioteca).
- 1144-1243: painel público das configurações (`_pubMsg`, `_refreshPublicPanel`, `copyPublicLink`, `changePassword`, `revokePublicSessions`).
- 1244-1349: lista e confirmação do picker. `folderPickerConfirm` chama `loadMedia`/`renderFiles`/`syncBulkBar`; trocar por guards `typeof`.
- 1461-1540, só a parte do card de estatística: extrair `_renderQueueStat()` (linhas 1492-1500, `stat-queue`). O resto de `_renderQueueSummary` vai para transcricoes.
- 1541-1548: `_settingsCache` + IIFE.
- 1604-1630: `esc`, `jsAttr`, `STATUS_MAP`.
- 1635-1647: `_view`. Fica comum porque árvore de pastas, estatísticas e `_populateFolderSelect` leem `visibility` e `folderFilter`.
- 1756-1761 `_filterByVisibility` e 1771-1780 `_filterByFolder`.
- 1812-1973: ETA e status (`_ratePerAudioSec`, `estimateRemainingSecs`, `fmtSecs`, `_PHASE_LABEL`, `renderStatus`). As linhas da biblioteca também usam.
- 2363-2389: listener de shift-range (`data-shift-range`).
- 2431-2513: dropdowns (`toggleDD`, `_positionDD`, `closeAllDDs` e listeners).
- 2517-2541: Escape global. O `isOpen` já devolve false quando o elemento não existe.
- 2902-3056: modal de upload (`openModal`, `_populateFolderSelect`, `onFolderSelectChange`, `validateNewFolderInput`, `resolveModalFolder`, `closeModal`, `handleOverlayClick`, `switchTab`).
- 3057-3084: `_TABLIST_GROUPS` (sem o grupo `main`) e `onTablistKey`.
- 3170: `formatBytes`. 3184-3343: ícones e hover preview (`_fileTypeFor`, `_fileTypeIconHtml`, `showMediaPreview`, `hideMediaPreview`, `_captureVideoFrame`).
- 3347-3422: drag e arquivos pendentes do modal. 3426-3618: lote do modal (`dispatchBatch`). 3622: `toggleAdvanced`.
- 3894-3996: `startTranscription`, `sendFile`. 4003-4005: no-ops de progresso.
- 4031-4118: `_activePolls`, `pollProgressForRow`, `_stopPoll`, `_updateRowStatus`.
- 4269-4344: toasts. 4351-4508: banners de limpeza e de versão do yt-dlp.
- 4513-4541: `visibilitychange` e `dragover` no body. 4549-4703: custom select (`enhanceSelects`).
- 4738-4764: `sendUrl`. 4867-4875: `_EXTRA_ICONES`. 4942-4952: `_chipsDeExtras`.
- 4981-5053: prévia de extras (`_urlDoExtra`, `baixarExtra`, `verExtra`, `_nomeCurto`, `fecharPreviewExtra`). `_nomeCurto` lê `files` e `_mediaFiles`, os dois comuns.
- 5639-5699: `updateQualityOptions`, `_mediaRefreshIntervals`, `_stopMediaRefresh`, `startDownloadOnly` (todos do modal).
- 5780-5797: `_SIC` e `sic()`. Redes sociais e assinaturas usam (linha 6466).
- 6357-6382: tema (`toggleTheme`…).
- Novos em common: `PAGE_URLS`, `goToPage(id, params)`, `flashToast(msg, type)` (sessionStorage `wt:flash`) e um guard de saída (`beforeunload` enquanto houver upload em andamento).

**`pages/transcricoes.js`** (atende `/transcricoes` e `/publicas`):
- `selected`, `_viewerFile`, `_viewerData`, `retryLoadHistory` (188).
- 1098-1143: `setFileVisibility`, `publishSelected`. 1350: `moveSelectedToFolder`.
- 1362-1460: filtros, ordenação e contagens (`setStatusFilter`, `setOriginalFilter`, `setFolderFilter`, `setSort`, `_renderSortIndicators`, `_renderStatusFilterCounts`, `_syncFolderButtonLabel`).
- 1461-1540: `_renderQueueSummary` (a caixa de fila; chama `_renderQueueStat`).
- 1549-1597: `promptMoveToFolder`, `promptRenameFile`.
- 1654-1734: estado na URL (`_VIEW_URL_*`, `_syncViewToUrl`, `_hydrateViewFromUrl`, `popstate`).
- 1736-1805: pipeline (`_STATUS_ORDER`, `_cmp`, `_sortValue`, `_filterBySearch`, `applyPipeline`, `_getVisibleFiles`).
- 1974-2213: linhas da tabela (`_rowSignature`, `_buildRowInner`, `_attachTbodyDelegation`, `renderFiles`).
- 2221-2310: `_hasActiveFilter`, `_syncEmptyStateCopy`, `toggleSearch`, `filterFiles`.
- 2314-2362 e 2391-2426: seleção (`handleCheckboxClick`, `toggleSelect`, `toggleAll`, `syncHeaderCheck`, `selectedVisibleIds`, `syncBulkBar`).
- 2543-2563: Cmd+A.
- 2568-2728: `viewFile`, `viewError`, `dlOriginalMedia`, `dlWithOriginal`, `openOriginalLink`, `copyOriginalLink`, `dlFile`, `_promptDeleteScope`, `deleteFile`.
- 2734-2898: `retryFile`, `retrySelected`, `downloadSelected`, `downloadAllZip`, `deleteSelected`.
- 4008-4030: `cancelTranscriptionById`.
- 4122-4265: viewer (`openViewer`, `_renderViewerActions`, `_setViewerMeta`, `deleteViewerFile`, `closeViewer`, `handleViewerOverlayClick`, `switchViewerTab`, `dlViewerFile`).
- 4709-4737: `loadGaps`, `downloadGapsTxt`.
- `irParaBiblioteca(file)` (hoje 4925-4940) vira navegação, ver seção 3.

**`pages/biblioteca.js`:**
- `_mediaSelected`, `_mediaView`.
- 4765-4866: `loadMedia`, `_isMediaOnMachine`, `_isMediaFailed`, `_getVisibleMedia`, `setMediaTypeFilter`, `_renderMediaTypeCounts`, `_renderMediaSpaceSummary`, `applyMediaFilterAndRender`, `_ensureMediaProgressPolling`.
- 4876-4912: `_chipDeTranscricao`, `_temPacote`, `_conteudoDoPacote`, `dlMediaCompleto`.
- 4913: `irParaTranscricao` (vira navegação). A parte que recebe `irParaBiblioteca` vem para cá, ver seção 3.
- 4953-4980: `_FORMATOS_DE_TRANSCRICAO`, `baixarTranscricaoDaMidia`.
- 5054-5638: grupos, linhas, seleção e lote (`_agruparMedia`, `_statusDoGrupo`, `toggleMediaGroup*`, `_comGrupoSelecionado`, `*MediaGroup`, `_linhaDeMidia`, `_linhaDeGrupo`, `renderMedia`, `handleMediaCheckboxClick`, `toggleMediaAll`, `_selectedVisibleMediaIds`, `syncMediaBulkBar`, `retrySelectedMedia`, `downloadSelectedMedia`, `deleteSelectedMedia`, `setMediaVisibility`, `publishSelectedMedia`, `cancelMediaDownload`, `dlMediaFile`, `retryMediaFile`, `deleteMediaFile`).
- 6611-6751: compressão a partir da biblioteca (`compressOneMedia`, `compressSelectedMedia`, `_compressFiles`, `pollCompression`).
- 6752-6829: pausar/retomar (`_taskIdForMediaFile`, `pauseMediaDownload`, `resumeMediaDownload`, `pauseDownload`, `resumeDownload`).
- 7449-7526: `transcribeSelectedMedia`, `moveSelectedMediaToFolder`, `transcribeOneMedia`, `moveOneMediaToFolder`.

**Demais páginas:**
- `pages/download.js`: 3630-3890 (`setAdvType`, `_toggleAdvSubOptions`, `setAdvUrlMode`, `_updateAdvBatchCount`, `submitAdvancedDownload`).
- `pages/redes-sociais.js`: 5703-6356, menos 5780-5797 (`setSocialNetwork`, `initSocialTab`, `refreshSocialDatasets`, `setSocialMode`, `startSocialCollect`, `pollSocialJob`, `loadSocialDataset`, `renderSocialGrid`, `socialCardClick`, `socialToggleAll`, `socialClearSel`, `submitSocialFetch`, `toggleSocialInsights`, `socialExport`…).
- `pages/assinaturas.js`: 6388-6610 (`loadSubscriptions`, `renderSubscriptions`, `addSubscription`, `toggleSubscription`, `deleteSubscription`, `downloadLatestFromSub`, `checkSubscriptionNow`).
- `pages/comprimir.js`: 6835-6989 (`handleCompress*`, `_enviarParaComprimir`, `_renderCompressRow`, `_acompanharCompressao`).
- `pages/armazenamento.js`: 6993-7448 (`loadStorage`, `_renderStorage*`, `toggleStorageCat`, `storageMarcarTodos`, `apagarSelecionados`, `limparCategoria`, `apagarSobras`, `previewStorageItem`, `fecharPreviewStorage`, `apagarDaPrevia`, `_MIME_PREV`, `_navegadorTocaEsse`, `_prevMontarPlayer`, `_prevCarregarMidia`, `_prevMediaErro`).
- **Some de vez:** 3085-3169 (`_MAIN_TAB_TITLES`, `_MAIN_TAB_CARDS`, `_ADMIN_ONLY_TABS`, `switchMainTab`).

### 1c. Funções usadas por mais de uma tela (todas em common)

`showToast`, `showConfirm`, `showChoice`, `showPrompt`, `showAlert`, `esc`, `jsAttr`, `formatBytes`, `renderStatus`, `toggleDD`, `closeAllDDs`, `enhanceSelects`, `attachFocusTrap`, `detachFocusTrap`, `openFolderPicker`, `folderPickerConfirm`, `_applyVisibility`, `_chipsDeExtras`, `verExtra`, `baixarExtra`, `_EXTRA_ICONES`, `_nomeCurto`, `_fileTypeIconHtml`, `showMediaPreview`, `hideMediaPreview`, `pollProgressForRow`, `_updateRowStatus`, `loadHistory`, `loadFolders`, `loadStats`, `sic`, `openModal`, `openSettings`, `onTablistKey`.

**Ponto de atenção:** `pollProgressForRow` termina chamando `loadMedia`. Isso já tem guard `typeof`. A biblioteca (7501, 6824), o modal e as transcrições usam essa função.

### 1d. Handlers inline que exigem funções globais

**No HTML:** `onTablistKey`, `switchMainTab` (some, vira link), `setStatusFilter`, `setOriginalFilter`, `setSort`, `filterFiles`, `toggleAll`, `setMediaTypeFilter`, `toggleMediaAll`, `transcribeSelectedMedia`, `*SelectedMedia`, `publishSelected`, `retrySelected`, `downloadSelected`, `downloadAllZip`, `moveSelectedToFolder`, `deleteSelected`, `setSocialMode`, `setSocialNetwork`, `startSocialCollect`, `loadSocialDataset`, `renderSocialGrid`, `socialToggleAll`, `toggleSocialInsights`, `socialClearSel`, `socialDownloadMetrics`, `socialFetchComments`, `submitSocialFetch`, `handleCompressDrop`/`DragOver`/`DragLeave`/`FileSelect`, `addSubscription`, `setAdvUrlMode`, `setAdvType`, `_updateAdvBatchCount`, `_toggleAdvSubOptions`, `submitAdvancedDownload`, os handlers do modal (`switchTab`, `setModalMode`, `handleDrop`, `handleFileSelect`, `handleBatch*`, `updateBatchCount`, `updateQualityOptions`, `updateBatchQualityOptions`, `onFolderSelectChange`, `validateNewFolderInput`, `toggleAdvanced`, `startTranscription`, `clearPendingFiles`, `closeModal`, `handleOverlayClick`), os do viewer (`switchViewerTab`, `loadGaps(_viewerFile.file)`, `downloadGapsTxt`, `closeViewer`, `handleViewerOverlayClick`), `_dialogCancel`, `closeFolderPicker`, `folderPickerCreateNew`, `folderPickerConfirm`, `fecharPreviewStorage`, `fecharPreviewExtra`, `openSettings`, `closeSettings`, `saveSettings`, `copyPublicLink`, `changePassword`, `revokePublicSessions`, `toggleTheme`, `doLogout`, `openSidebar`, `closeSidebar`, `promptCreateFolder`, `dismissCleanupBanner`, `runOldMediaCleanup`, `dismissYtdlpBanner`, `updateYtdlp`.

**Dentro de template strings do JS:** `viewFile`, `viewError`, `dlFile`, `dlViewerFile`, `deleteFile`, `retryFile`, `promptRenameFile`, `promptMoveToFolder`, `setFileVisibility`, `cancelTranscriptionById`, `dlOriginalMedia`, `dlWithOriginal`, `openOriginalLink`, `copyOriginalLink`, `irParaBiblioteca`, `irParaTranscricao`, `handleCheckboxClick`, `handleMediaCheckboxClick`, `toggleMediaGroup`, `toggleMediaGroupAll`, `*MediaGroup`, `transcribeOneMedia`, `moveOneMediaToFolder`, `compressOneMedia`, `pauseMediaDownload`, `resumeMediaDownload`, `cancelMediaDownload`, `retryMediaFile`, `deleteMediaFile`, `dlMediaFile`, `dlMediaCompleto`, `baixarTranscricaoDaMidia`, `setMediaVisibility`, `verExtra`, `baixarExtra`, `showMediaPreview`, `hideMediaPreview`, `toggleDD`, `selectFolder`, `toggleFolderExpand`, `folderMenu`, `_pickerSelect`, `removePendingFile`, `socialCardClick`, `socialHover`, `socialQuickDownload`, `socialExport`, `toggleSubscription`, `deleteSubscription`, `downloadLatestFromSub`, `checkSubscriptionNow`, `toggleStorageCat`, `storageMarcarTodos`, `apagarSelecionados`, `limparCategoria`, `apagarSobras`, `previewStorageItem`, `apagarDaPrevia`, `_prevCarregarMidia`, `_prevMediaErro`, `deleteViewerFile`.

**Conclusão:** nada de `type="module"`, nada de IIFE em volta dos arquivos, nada de `'use strict'` que mude o comportamento.

---

## 2. Elementos fora dos cards: onde vivem

- **No layout (comuns):** sidebar, topbar, stats-row, os dois banners, sidebar-backdrop, `#overlay` (upload), `#dialog-overlay`, `#folder-picker-overlay`, `#extra-preview-overlay`, `#settings-overlay`, `#toast-area`. O painel `#hover-preview` é criado sob demanda por `_ensurePreviewPanel`.
- **No bloco `modals` da página:** `#viewer-overlay` só em transcricoes e publicas; `#storage-preview-overlay` só em armazenamento.
- **Topbar:**
  - `page-title` vem do servidor.
  - `.topbar-search` só aparece quando `page in ("transcricoes", "publicas")`, controlado com `{% if %}`. Hoje, em outras abas, ela filtra uma tabela invisível.
  - O breadcrumb `#breadcrumb-folder` aparece só nessas mesmas duas páginas.
- **Menu:**
  - Os `<button role="tab" onclick="switchMainTab">` viram `<a class="app-nav-item" href="/biblioteca" aria-current="page">`.
  - Itens admin-only continuam com a classe `admin-only` e, além disso, o servidor pode omiti-los quando o papel não é admin.
  - O botão "Configurações" continua `<button onclick="openSettings()">`.
  - Tirar `role="tablist"` e `role="tab"` do nav (vira `<nav aria-label="Seções">`).
  - CSS (`style.css:190-199`): duplicar os seletores `[aria-selected="true"]` para `[aria-current="page"]` e acrescentar `a.app-nav-item { text-decoration:none; color:inherit }`.
- **O papel no `<body>`:** hoje `loadSession` (`app.js:33`) escreve `body.dataset.role` e o CSS (`style.css:1349`) esconde `.admin-only`. Recomendo que o servidor já renderize `<body data-role="admin|public" data-page="…">`. Isso evita o pisca de controles de admin e não quebra nada, porque `loadSession` reescreve o mesmo valor.

---

## 3. Fluxos que cruzam telas, com navegação real

Hoje não existe uso de `location.hash` nem de aba guardada em localStorage. O único estado na URL são os filtros de transcrições: `?q, status, orig, pasta, vis, ord, dir` (`app.js:1654-1734`).

| Fluxo (origem) | Hoje | Novo |
|---|---|---|
| Transcrições → "abrir na Biblioteca" (`irParaBiblioteca`, 4925, chamado da linha de transcrição) | `switchMainTab('media')`, abre o grupo, rola e destaca | `location.href = '/biblioteca?item=' + encodeURIComponent(file)`. Em `biblioteca.js`, o `PAGE_INIT` faz `await loadMedia()`, lê `item`, faz `_mediaGruposAbertos.add(item.group)`, `renderMedia(...)`, rola e destaca (copiar 4929-4939), depois `history.replaceState` tirando o `?item`. |
| Biblioteca → "ver transcrição" (`irParaTranscricao`, 4913) | troca de aba e `viewFile` | `location.href = '/transcricoes?abrir=' + enc(file)`. Em `transcricoes.js`, ler `abrir` **antes** do primeiro `renderFiles`, porque `_syncViewToUrl` (1670) recria a query só com chaves de `_view` e apagaria o parâmetro. Depois do `loadHistory`, achar `files.find(x => x.file === abrir)` e chamar `viewFile(id)`. Se não achar: toast "Transcrição não encontrada." |
| Biblioteca → transcrever selecionados (7449-7506) | `switchMainTab('transcriptions')` + `pollProgressForRow` | `flashToast(...)` e `goToPage('transcricoes')`. Os polls voltam sozinhos via `resumeActivePolling` no boot (`/api/active-tasks`). |
| Redes Sociais → buscar mídia/transcrever (6250-6251) | depois de 900 ms, vai para transcrições ou mídia | `flashToast(msg)` e depois `goToPage(res.transcribing ? 'transcricoes' : 'biblioteca')` |
| Download Avançado → enviar (3882) | `switchMainTab('media')` | `flashToast` e `goToPage('biblioteca')` |
| Modal → lote só-download (3603) e URL só-download (`startDownloadOnly`, 5686) | `switchMainTab('media')` + intervalos de `loadMedia` | Se `PAGE_ID === 'biblioteca'`, manter o comportamento atual; senão `flashToast` e `goToPage('biblioteca')`. Ali, `_ensureMediaProgressPolling` cuida do progresso. |
| Modal → enviar arquivo ou lote para transcrever | fica na aba atual | Fica na página atual (igual a hoje). Mostrar toast. **Não navegar enquanto `sendFile` estiver em andamento**; ver o guard em riscos. |
| Árvore de pastas (`selectFolder`, 757) | filtra a tabela de transcrições | Se a página for transcricoes ou publicas, comportamento atual. Senão, `location.href = PAGE_URLS.transcricoes + '?pasta=' + enc(path)`. Em `publicas`, preservar `/publicas`. |
| "Gerenciar acesso" no `public-banner` | `openSettings()` | igual (common) |
| Aba "Públicas" | mesmo card com `_view.visibility='public'` (3114-3168) | `/publicas` usa o template `transcricoes.html` e o script `transcricoes.js`. O `PAGE_INIT` faz `if (PAGE_ID==='publicas') { _view.visibility='public'; _syncPublicBanner('admin-public'); }`. Tirar `vis` de `_VIEW_URL_MAP` e `_VIEW_URL_DEFAULTS`: a visibilidade agora é a rota. Para a equipe, `loadSession` continua forçando `'all'` e a faixa `public-only`. |
| Estado de UI perdido ao navegar | — | Seleções se perdem (aceitável). `_expandedFolders` (639) pode ir para sessionStorage `wt:folders-open` (opcional). Tema, preset de compressão e "lembrar depois" dos banners já ficam em localStorage. |
| Link público nas configurações (`_refreshPublicPanel`, 1161: `location.origin`) | `/` | Continua funcionando, porque `/` redireciona. |

---

## 4. Rotas no FastAPI e autenticação

**1. Tabela única** em `whisper-app.py`, perto da linha 1371:
```python
_PAGES = {  # id: (rota, título, admin_only, script)
  "transcricoes": ("/transcricoes", "Transcrições", False, "transcricoes"),
  "publicas":     ("/publicas", "Transcrições Públicas", True, "transcricoes"),
  "biblioteca":   ("/biblioteca", "Biblioteca de Mídia", False, "biblioteca"),
  "download":     ("/download", "Download Avançado", False, "download"),
  "assinaturas":  ("/assinaturas", "Assinaturas", True, "assinaturas"),
  "redes-sociais":("/redes-sociais", "Redes Sociais", True, "redes-sociais"),
  "armazenamento":("/armazenamento", "Armazenamento", True, "armazenamento"),
  "comprimir":    ("/comprimir", "Comprimir Vídeo", True, "comprimir"),
}
```
Mais `_NAV` (ordem e grupos "Meu acervo", "Trazer conteúdo", "Ferramentas", com os SVGs de `index.html:37-74`) para o layout.

**2. Função pura e testável** `_page_redirect_for(path, role) -> str | None`. Devolve `"/transcricoes"` quando a página é admin-only e o papel não é admin. Chamar dentro de `_auth_and_csrf_guard` (1377), logo depois do bloco `/api/social/` (1413):
```python
dest = _page_redirect_for(path, role)
if dest: return RedirectResponse(dest, status_code=303)
```
Para página HTML, o redirect é melhor que 403 (403 vira beco sem saída). A defesa real continua nas APIs (`_require_admin`, 181).

**3. Renderização** `_render_page(page_id, role) -> HTMLResponse`, síncrona e sem precisar de `Request` (assim o teste chama direto):
- `jinja2.Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=False)` criado uma vez.
- Global `asset(rel)` que devolve `/static/<rel>?v=<mtime>`, substituindo o `str.replace` de 1572-1575.
- Contexto: `page`, `title`, `role`, `nav`.
- Header `Cache-Control: no-cache, must-revalidate`, como em 1581.

**4. Rotas:** um `@app.get(rota, response_class=HTMLResponse)` por página, gerado em loop (com closure, cuidado com o late binding). Cada rota chama `_render_page(pid, _role_of(request))`.

**5. Compatibilidade:** `/` (substitui `serve_html` em 1564) devolve 303:
- `?vis=public` e admin → `/publicas?` + os outros parâmetros;
- `?aba=<tab>` (transição) → a rota mapeada (`transcriptions`→transcricoes, `public`→publicas, `media`→biblioteca, `advanced`→download, `subs`→assinaturas, `social`→redes-sociais, `storage`→armazenamento, `compress`→comprimir);
- o resto → `/transcricoes` + a query string original, preservando `q, status, orig, pasta, ord, dir`.

Manter um alias `serve_html` para essa função de redirect, ou atualizar o teste (seção 5).

**6. O que não muda:** `serve_login` (1438) continua redirecionando para `/`; `login.html:95` continua com `location.replace('/')`. `_OPEN_PATHS` não muda, porque as páginas novas exigem sessão e quem não tem vai para `/login` pelo bloco 1405-1408.

**7.** `HTML_FILE` (84) só é removido na última etapa. Criar `TEMPLATES_DIR = os.path.join(SCRIPT_DIR, "templates")`.

---

## 5. Testes que leem `index.html` ou `app.js` como texto

| Arquivo | O que verifica | Adaptação |
|---|---|---|
| `tests/test_agrupamento_biblioteca.py:18-38` | extrai `_agruparMedia` e `_statusDoGrupo` de `static/app.js` e roda no node | usar `ler_js()` |
| `tests/test_carrossel_imagem.py:373-381` | "carrossel" no JS; texto antigo ausente | `ler_js()` |
| `tests/test_qualidade_download.py:355-360` | trecho a partir de `const q = document.getElementById('adv-quality-select')` (dentro de `setAdvType`) | `ler_js()` (vai para `download.js`) |
| `tests/test_revisao_extras.py:40-44, 165-178` | `podeLegenda`; `_corpo("setAdvType")` | `ler_js()` |
| `tests/test_revisao_extras.py:141-158` | textos do card advanced e `id="extra-preview-overlay"` no index | `ler_html()` |
| `tests/test_revisao_extras.py:161-164` | `</div><!-- /.app-shell -->` vem **antes** de `extra-preview-overlay` | usar a página renderizada `render("biblioteca")` |
| `tests/test_social_markdown.py:148-153` | linha com `id="social-max"` no index; texto ausente no JS | `ler_html()` / `ler_js()` |
| `tests/test_simetria_abas.py:26-43, 94-136, 139-143` | várias strings e `_corpo()` em `app.js` (`baixarTranscricaoDaMidia`, `_FORMATOS_DE_TRANSCRICAO = [` **aparece uma vez só**, `_chipsDeExtras(f)` ≥ 2, `_nomeCurto` lê as duas listas) | `ler_js()`. A contagem de ocorrência única continua valendo no conjunto de arquivos. |
| `tests/test_storage.py:184` | `asyncio.run(app.serve_html())` tem `no-cache` | `app._render_page("transcricoes", "admin").headers` (função síncrona) |
| `tests/test_storage.py:233-246` | `storage-preview-overlay`, `settings-overlay`, `viewer-overlay`, `dialog-overlay` vêm depois do `rindex("</div><!-- /.app-shell -->")` | renderizar a página onde cada modal existe: armazenamento para storage-preview, transcricoes para viewer, qualquer uma para settings e dialog |
| `tests/test_vinculo_biblioteca_transcricao.py:151-175` | `irParaTranscricao`, `irParaBiblioteca`, `dlMediaCompleto`… existem; `irParaTranscricao('${jsAttr(f.file)}'` e `irParaBiblioteca('${jsAttr(f.file)}'`; `_mediaGruposAbertos.add(item.group)` nos primeiros 1200 caracteres depois de `async function irParaBiblioteca` | `ler_js()`. **Atenção:** o último teste vai quebrar porque o `add` passa para o handler de `?item=` na biblioteca. Reescrever para conferir que (a) `irParaBiblioteca` navega para `/biblioteca?item=` e (b) o init da biblioteca contém `_mediaGruposAbertos.add(item.group)`. Manter os nomes `irParaBiblioteca`/`irParaTranscricao` como funções globais. |
| `tests/test_transcrever_biblioteca.py:187-198` | `html.split('id="media-bulk-bar"')[1].split("</div>\n    </div>")[0]` contém `transcribeSelectedMedia()`; funções existem | `ler_html()`. O split depende da indentação exata (`</div>\n    </div>`), então preservar a indentação ao recortar o card ou ajustar o teste. |

**Também:** `auditar-tela.sh:62-63` chama `switchMainTab(...)` dentro da página. Trocar por abrir `APP_URL + rota` (mapa `transcriptions→/transcricoes`, `social→/redes-sociais`, `media→/biblioteca`, `advanced→/download`). O `README.md:343-346` precisa de árvore atualizada.

**Helper novo** `tests/_front.py`, a criar na etapa E0:
- `ler_js()`: concatena `static/js/common.js` e `static/js/pages/*.js` (ordenados), com fallback para `static/app.js` enquanto ele existir. Na transição é tudo o que existir.
- `ler_html()`: concatena `templates/layout.html` e `templates/pages/*.html`, com fallback para `index.html`.
- `render(page_id, role="admin")`: carrega o módulo e chama `_render_page`; fallback para o conteúdo de `index.html`.

**Testes novos** (`tests/test_paginas.py`):
1. Cada página renderiza e contém o id do seu card, `toast-area`, `dialog-overlay`, `settings-overlay` e os scripts `common.js` e `pages/<script>.js`.
2. Todo modal fica depois do fim do `.app-shell`.
3. `_page_redirect_for` devolve redirect para equipe em `/publicas`, `/assinaturas`, `/redes-sociais`, `/armazenamento`, `/comprimir`, e None para admin e para as páginas abertas.
4. **Integridade dos handlers:** para cada página, extrair por regex `on\w+="\s*([A-Za-z_]\w*)\(` do HTML renderizado e `on\w+="([A-Za-z_]\w*)\(` das template strings do `pages/<script>.js`. Conferir que cada nome está declarado (`function NOME(` / `async function NOME(` / `const NOME =`) em `common.js` ou no JS da página. Ignorar `if`, `event`, `this`, `document`. **É a principal rede de segurança para os agentes.**
5. **Sem declarações duplicadas:** os nomes de topo (`^(let|const|var|function|async function) NOME`) de `common.js` e de cada `pages/*.js` não se repetem.
6. Se o node existir: `node --check` em cada arquivo JS.

---

## 6. Etapas para os agentes executores

Ordem pensada para o app funcionar a cada etapa (padrão strangler). Verificação padrão em todas:
- `./venv/bin/python -m pytest tests/ -q` verde;
- subir com `./venv/bin/python whisper-app.py` e abrir `http://127.0.0.1:7860`;
- nenhum erro no console;
- testar como admin **e** como equipe (senha de funcionário).

**E0. Rede de testes (sem mudar o app)**
- Arquivos: `tests/_front.py` (novo), os 9 testes da seção 5 passando a usar o helper, `tests/test_paginas.py` com o teste 4 (handlers) e o 6 rodando sobre `index.html` + `app.js`.
- Pronto quando: 593 testes ou mais passando, sem tocar em `index.html`, `app.js` ou `whisper-app.py`.

**E1. Extrair `static/js/common.js` sem mudar comportamento**
- Mover para `common.js` exatamente as faixas listadas em 1b "common" (cortar e colar, sem reescrever). O `app.js` fica com o resto.
- Mover `init(); enhanceSelects();` (4707) para o fim do `app.js`.
- Em `index.html`, `<script src="/static/js/common.js" defer>` **antes** de `app.js`. Em `serve_html`, acrescentar o `replace` de cache-busting para o novo arquivo.
- Pronto quando: teste de duplicatas verde; testes verdes; todas as abas funcionam como antes (abrir cada uma, enviar um arquivo pequeno, abrir viewer, mover para pasta, configurações, tema, logout).

**E2. Ganchos de navegação em `common.js` (ainda SPA)**
- Adicionar `PAGE_ID` (lido de `body.dataset.page`, valor padrão `'spa'`), `PAGE_URLS`, `goToPage(id, params)`, `flashToast` mais a leitura dele no boot, `PAGE_INIT` e `bootCommon` em `DOMContentLoaded`.
- Guards `typeof` em `loadHistory` (renderFiles), ETA tick (`_renderQueueSummary`), `folderPickerConfirm`, `promptRenameFolder`/`promptDeleteFolder`, `pollProgressForRow` (já tem).
- Separar `_renderQueueStat()`.
- `selectFolder` passa a navegar quando `#files-tbody` não existe.
- Guard de upload: contador `_uploadsEmAndamento` em `sendFile` (3962), `_enviarParaComprimir` (6867) e `dispatchBatch`, com `beforeunload` que pede confirmação enquanto o contador for maior que zero.
- Pronto quando: tudo igual a E1; `PAGE_ID === 'spa'`.

**E3. Infra de templates no servidor**
- Criar `templates/layout.html` com a casca de `index.html` (linhas 1-189, 1027-1032, os modais comuns, toast) e o nav gerado de `_NAV`.
- `templates/pages/spa.html` recebe **todos** os cards atuais e o viewer/storage-preview no bloco `modals`; o bloco `scripts` carrega `app.js`.
- Em `whisper-app.py`: `_PAGES`, `_NAV`, `_render_page`, `_page_redirect_for` (ainda sem páginas reais). `/` passa a renderizar `spa`.
- Nos itens do nav: páginas ainda não extraídas apontam para `/?aba=<tab>`. Em `app.js`, ler `?aba=` no boot e chamar `switchMainTab`. `_syncViewToUrl` deve preservar `aba` enquanto o SPA existir.
- Atualizar o teste `serve_html` para `_render_page`.
- Pronto quando: o HTML de `/` é equivalente ao antigo (os mesmos ids; um `diff` dos ids de `index.html` contra a página renderizada dá vazio); todas as abas funcionam via `/?aba=`.

**E4 a E9. Uma página por etapa**, na ordem: **armazenamento → comprimir → assinaturas → redes-sociais → download → biblioteca**. Em cada uma:
1. `templates/pages/<id>.html`: card recortado de `spa.html`, sem `display:none`, mais os modais próprios (armazenamento leva o storage-preview).
2. `static/js/pages/<id>.js`: funções movidas de `app.js` conforme 1b, terminando com `PAGE_INIT = async () => { … }`. O init é o que `switchMainTab` fazia para a aba: armazenamento → `loadStorage()`; assinaturas → `loadSubscriptions()`; redes-sociais → `initSocialTab()`; biblioteca → `loadMedia()` mais o tratamento de `?item=`; comprimir e download não têm init.
3. Registrar em `_PAGES`; o nav passa a usar a rota limpa.
4. Remover o card de `spa.html`, a entrada de `_MAIN_TAB_*` e as chamadas `switchMainTab('<tab>')`, que passam a ser `goToPage(...)`.

- **Na biblioteca:** reescrever `irParaBiblioteca` (fica em `app.js`, depois em transcricoes) como navegação, e `irParaTranscricao` como `goToPage('transcricoes', {abrir: file})`. O SPA precisa tratar `?abrir=` até a E10. Ajustar `transcribeSelectedMedia`, `compress*` e `startDownloadOnly`.
- **Pronto quando:** a rota abre direto com F5 e mantém a tela; o link do menu fica com `aria-current`; a equipe que acessa uma rota admin-only cai em `/transcricoes`; testes 1-6 verdes.
- **Checagem por página:**
  - armazenamento: abrir uma categoria, ver prévia, apagar um item de teste;
  - comprimir: arrastar um arquivo e acompanhar;
  - assinaturas: criar, pausar, "verificar agora";
  - redes sociais: abrir uma coleta anterior, selecionar, "Transcrever" leva para `/transcricoes` com o toast;
  - download: enviar uma URL leva para `/biblioteca` com o item em progresso;
  - biblioteca: "ver transcrição" abre o viewer em `/transcricoes`, "abrir na Biblioteca" destaca a linha, mover para pasta, publicar, transcrever selecionados.

**E10. Transcrições e Públicas; o SPA deixa de existir**
- Renomear o que sobrou: `spa.html` vira `pages/transcricoes.html`, com o viewer em `modals`; `app.js` vira `static/js/pages/transcricoes.js`.
- `PAGE_INIT`: tratar `publicas` (seção 3) e `?abrir=`; `renderFiles`, `syncBulkBar`, `_renderStatusFilterCounts`, `renderFolderTree`.
- Mover o Cmd+A para cá.
- Apagar `switchMainTab`, `_MAIN_TAB_*`, `_ADMIN_ONLY_TABS` e o suporte a `?aba=` no JS. `/` vira o redirect da seção 4.5.
- Remover `index.html`, `static/app.js` e o fallback do `tests/_front.py`. Atualizar `auditar-tela.sh` e o README.
- Pronto quando:
  - `grep -rn "switchMainTab\|app\.js\|index\.html" static templates whisper-app.py tests` só encontra comentários;
  - `/?status=done&pasta=X` vai para `/transcricoes?status=done&pasta=X`;
  - `/?vis=public` (admin) vai para `/publicas`;
  - a equipe em `/publicas` vai para `/transcricoes`;
  - filtros persistem com F5 e Voltar.

**E11 (opcional). Limpeza**
- CSS `[aria-current]`.
- Retomar a coleta social em andamento (guardar o `job_id` em sessionStorage e chamar `pollSocialJob` no init).
- `_expandedFolders` em sessionStorage.

Cada etapa de E4 a E9 é independente das outras, desde que E0 a E3 estejam feitas. Dá para entregar a um agente por vez, sempre em sequência porque todas mexem em `app.js` e `spa.html`.

---

## 7. Riscos e pontos de decisão

1. **Declaração duplicada ou ausente.** Um `let` repetido entre arquivos derruba a página; uma função que ficou no arquivo errado deixa um `onclick` morto em silêncio. Mitigação: os testes 4 e 5 da E0, e conferir o console em cada página.
2. **Uploads cortados pela navegação.** Hoje dá para trocar de aba durante um `sendFile` ou um upload de compressão; com navegação real o fetch aborta. O guard `beforeunload` (E2) é obrigatório, e os redirecionamentos automáticos (`goToPage` depois de enviar) só podem acontecer depois que o POST respondeu, como já é o caso.
3. **Polls e toasts somem ao navegar.** Os polls voltam via `resumeActivePolling` (`/api/active-tasks`); toasts emitidos logo antes de navegar precisam de `flashToast`.
   - `resumeActivePolling` também faz `POST /api/reset-stale` a cada carregamento de página (antes era uma vez). É idempotente e o servidor já roda `_reset_stale_on_boot()` no lifespan, mas há uma pequena janela: uma entrada "queued" gravada antes do `task_id` existir em `_tasks` seria marcada como erro.
   - Decisão: manter, ou chamar reset-stale só uma vez por sessão do navegador (flag em sessionStorage) ou só em `/transcricoes`.
4. **Fetch extra.** Toda página carrega `/api/history` porque stats, fila, picker e `_nomeCurto` dependem de `files`. Decisão: aceitar, ou esconder a stats-row fora de transcricoes e pular `loadHistory` nessas páginas, o que exige guards em `_nomeCurto` e no picker.
5. **Busca do topo e árvore de pastas fora de Transcrições.** A recomendação é esconder a busca e fazer a árvore navegar para `/transcricoes?pasta=`. Alternativa: esconder a árvore inteira fora de transcrições e públicas.
6. **`/publicas` como rota própria versus `/transcricoes?vis=public`.** Recomendo a rota própria, pelo item próprio no menu e pelo bloqueio no servidor. Isso implica remover `vis` do estado na URL.
7. **Coleta social em andamento é perdida ao sair da página.** O job continua no servidor, mas a tela não retoma. Decisão: aceitar ou fazer a E11.
8. **Redirect 303 versus 403 nas páginas admin-only para a equipe.** Recomendo 303 para `/transcricoes`. As APIs continuam com 403.
9. **Jinja2 versus montagem com `str.replace`.** Jinja já está instalado e dá herança de blocos. Usar `autoescape=False` (fragmentos são HTML confiável) e **nunca** interpolar dado de usuário no template.
10. **Indentação e testes frágeis.** `test_transcrever_biblioteca.py:191` depende de `"</div>\n    </div>"`. Recortar os cards preservando a indentação ou ajustar o teste.
11. **Fluxo de teclado.** Os links do menu perdem a navegação por setas (`onTablistKey 'main'`). É o comportamento correto para links, mas é uma mudança de UX a comunicar.
12. **Cache.** Cada página precisa de `no-cache` e todo JS novo precisa do `?v=mtime` via `asset()`. Sem isso o navegador pode misturar `common.js` novo com página velha, o mesmo problema que o comentário de `whisper-app.py:1576-1580` descreve.

### Arquivos críticos para a implementação
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor/static/app.js
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor/index.html
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor/whisper-app.py (middleware 1371-1421, `serve_html` 1564-1582, constantes 84-86)
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor/static/style.css (190-199 nav, 1349 admin-only)
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor/tests/test_simetria_abas.py, test_vinculo_biblioteca_transcricao.py, test_storage.py, test_revisao_extras.py, test_transcrever_biblioteca.py (mais `auditar-tela.sh`)

