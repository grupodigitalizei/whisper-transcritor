let _mediaSelected = new Set();
const _mediaView = { type: 'all' }; // 'all' | 'audio' | 'video' | 'image'

    async function loadMedia() {
      try {
        const res = await fetch('/api/media-history');
        _mediaFiles = await res.json();
        applyMediaFilterAndRender();
        _ensureMediaProgressPolling(_mediaFiles);
      } catch { /* ignore */ }
    }

    // Regra de visibilidade: a Biblioteca de Mídia só lista o que ainda está
    // fisicamente salvo na máquina (on_disk) — exceto downloads em andamento
    // (queued/processing), que ficam visíveis para permitir cancelar mesmo
    // antes do arquivo existir por completo no disco.
    function _isMediaOnMachine(m) {
      return m.on_disk || m.status === 'queued' || m.status === 'processing';
    }

    function _isMediaFailed(m) {
      return m.status === 'error' || m.status === 'cancelled';
    }

    function _getVisibleMedia() {
      // "Falharam" é uma visão à parte: itens com erro/cancelado normalmente
      // não estão on_disk, então ficariam escondidos pelo filtro padrão — sem
      // esse chip não haveria como selecioná-los pra tentar de novo.
      if (_mediaView.type === 'failed') return _mediaFiles.filter(_isMediaFailed);
      let arr = _mediaFiles.filter(_isMediaOnMachine);
      if (_mediaView.type !== 'all') arr = arr.filter(m => m.type === _mediaView.type);
      return arr;
    }

    function setMediaTypeFilter(type) {
      _mediaView.type = type;
      document.querySelectorAll('.chip[data-mtype]').forEach(el => {
        el.setAttribute('aria-pressed', el.dataset.mtype === type);
      });
      const sel = document.getElementById('mtype-filter-select');
      if (sel) sel.value = type;
      applyMediaFilterAndRender();
    }

    function _renderMediaTypeCounts() {
      const onMachine = _mediaFiles.filter(_isMediaOnMachine);
      const counts = { all: onMachine.length, audio: 0, video: 0, image: 0,
                        failed: _mediaFiles.filter(_isMediaFailed).length };
      for (const m of onMachine) if (counts[m.type] !== undefined) counts[m.type]++;
      const mtypeLabels = { all: 'Todos', audio: 'Áudio', video: 'Vídeo',
                            image: 'Imagem', failed: 'Falharam' };
      for (const k of Object.keys(counts)) {
        const el = document.getElementById('mchip-count-' + k);
        if (el) el.textContent = counts[k];
        const opt = document.getElementById('opt-mtype-' + k);
        if (opt) opt.textContent = `${mtypeLabels[k]} (${counts[k]})`;
      }
    }

    // Soma o espaço ocupado pelo conjunto atualmente visível (respeita o filtro
    // de tipo) — só conta arquivos que estão de fato on_disk (downloads ainda em
    // andamento não têm tamanho final ainda).
    function _renderMediaSpaceSummary(visible) {
      const el = document.getElementById('media-space-summary');
      if (!el) return;
      const onDisk = visible.filter(m => m.on_disk);
      const totalBytes = onDisk.reduce((s, m) => s + (m.size_bytes || 0), 0);
      el.textContent = onDisk.length
        ? `${onDisk.length} arquivo${onDisk.length !== 1 ? 's' : ''} · ${formatBytes(totalBytes)} ocupados`
        : '—';
    }

    function applyMediaFilterAndRender() {
      _renderMediaTypeCounts();
      const visible = _getVisibleMedia();
      _renderMediaSpaceSummary(visible);
      renderMedia(visible);
      syncMediaBulkBar();
    }

    // For any media row whose status is "processing" (mid-download), look up
    // its task_id via /api/active-tasks and start the standard row poller —
    // the badge will then live-update with "Baixando X%" until done/error/cancelled.
    async function _ensureMediaProgressPolling(mediaList) {
      const active = (mediaList || []).filter(m => m.status === 'processing' || m.status === 'queued');
      if (!active.length) return;
      try {
        const res = await fetch('/api/active-tasks');
        if (!res.ok) return;
        const tasks = await res.json();
        // Index tasks by filename for O(1) lookup
        const byFile = new Map();
        for (const [tid, t] of Object.entries(tasks)) {
          if (t.filename) byFile.set(t.filename, tid);
        }
        for (const m of active) {
          const tid = byFile.get(m.file);
          if (tid && !_activePolls[tid]) pollProgressForRow(tid, m.file);
        }
      } catch { /* ignore */ }
    }

    // Biblioteca e Transcrições são o MESMO item visto de dois lados. O chip é
    // o caminho de ida: mostra o estado da transcrição e leva até ela.
    function _chipDeTranscricao(f) {
      const t = f.transcript;
      if (!t) return '';
      if (t.status === 'done') {
        return `<button type="button" class="ftag ftag-transcrito" title="Abrir a transcrição deste item${t.model ? ` (modelo ${esc(t.model)})` : ''}"
                  onclick="irParaTranscricao('${jsAttr(f.file)}', event)">
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>Transcrição
        </button>`;
      }
      if (t.status === 'error') {
        return `<button type="button" class="ftag ftag-transcrito-erro" title="A transcrição deste item falhou — clique para ver o motivo"
                  onclick="irParaTranscricao('${jsAttr(f.file)}', event)">
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>Transcrição falhou
        </button>`;
      }
      return `<span class="ftag ftag-transcrevendo" title="Transcrição em andamento — acompanhe na aba Transcrições">
        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>Transcrevendo…
      </span>`;
    }

    // O que entra no ZIP "tudo": extras + transcrição, quando houver.
    function _temPacote(f) {
      return !!(f.extras?.length || f.transcript?.status === 'done');
    }

    function _conteudoDoPacote(f) {
      const partes = [];
      if (f.transcript?.status === 'done') partes.push('transcrição');
      (f.extras || []).forEach(x => partes.push(x.label.toLowerCase()));
      return partes.join(' + ');
    }

    function dlMediaCompleto(filename) {
      closeAllDDs();
      window.location = `/api/download-media-full/${encodeURIComponent(filename)}`;
    }

    // Biblioteca -> Transcrições: o viewer abre em /transcricoes?abrir=<arquivo>.
    function irParaTranscricao(file, ev) {
      ev?.stopPropagation();
      closeAllDDs();
      goToPage('transcricoes', { abrir: file });
    }

    // Formatos em que uma transcrição sai. Uma lista só, usada pelas duas abas
    // — se um formato novo aparecer, ele aparece nos dois lugares.
    const _FORMATOS_DE_TRANSCRICAO = [
      { value: 'txt',        label: 'TXT',        description: 'O texto corrido, sem marcações',
        icon: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>` },
      { value: 'srt',        label: 'SRT',        description: 'Legendas com tempo, para vídeo',
        icon: `<rect x="3" y="3" width="18" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/>` },
      { value: 'timestamps', label: 'Timestamps', description: 'O texto com a marca de tempo de cada trecho',
        icon: `<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>` },
      { value: 'md',         label: 'Markdown',   description: 'Formatado, para colar em documento',
        icon: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="9" y1="13" x2="15" y2="13"/><line x1="9" y1="17" x2="13" y2="17"/>` },
      { value: 'json',       label: 'JSON',       description: 'Os dados crus, para programar em cima',
        icon: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>` },
    ];

    // Baixar a transcrição a partir da BIBLIOTECA. A rota é por nome de
    // arquivo, o mesmo dos dois lados — não depende da aba de Transcrições
    // ter sido aberta nesta sessão.
    async function baixarTranscricaoDaMidia(file) {
      closeAllDDs();
      const fmt = await showChoice({
        title: 'Baixar a transcrição',
        message: `De "${_nomeCurto(file)}". Em que formato?`,
        iconKind: 'info',
        choices: _FORMATOS_DE_TRANSCRICAO,
      });
      if (!fmt) return;
      window.location = `/api/download/${encodeURIComponent(file)}/${fmt}`;
    }

    // Grupos abertos na Biblioteca. Vive fora do render porque um loadMedia()
    // não pode fechar o que o usuário acabou de abrir.
    let _mediaGruposAbertos = new Set();

    function _agruparMedia(data) {
      // Um item por post: as N fotos de um carrossel são um download só, e
      // listá-las soltas enche a Biblioteca de linhas sem relação aparente.
      // A ordem de aparição do primeiro membro define onde o grupo entra.
      const grupos = [];
      const porId = new Map();
      data.forEach(f => {
        if (!f.group) { grupos.push({ solo: f }); return; }
        let g = porId.get(f.group);
        if (!g) {
          g = { id: f.group, nome: f.group_name || f.name, itens: [] };
          porId.set(f.group, g);
          grupos.push(g);
        }
        g.itens.push(f);
      });
      return grupos.map(g => {
        if (g.solo) return g;
        g.itens.sort((a, b) => (a.group_index || 0) - (b.group_index || 0));
        // Sobrou um item só (os outros foram excluídos): a linha-mestre não
        // agrupa mais nada, então vira item comum.
        return g.itens.length === 1 ? { solo: g.itens[0] } : g;
      });
    }

    // Status do grupo: o pior estado manda. Um carrossel com um item em erro
    // não pode aparecer como "concluído".
    function _statusDoGrupo(itens) {
      for (const s of ['error', 'cancelled', 'processing', 'queued', 'paused']) {
        if (itens.some(i => i.status === s)) return s;
      }
      return 'done';
    }

    function toggleMediaGroup(gid) {
      _mediaGruposAbertos.has(gid) ? _mediaGruposAbertos.delete(gid)
                                   : _mediaGruposAbertos.add(gid);
      renderMedia(_getVisibleMedia());
    }

    function toggleMediaGroupAll(gid, cb) {
      const itens = _mediaFiles.filter(m => m.group === gid);
      itens.forEach(m => cb.checked ? _mediaSelected.add(m.id) : _mediaSelected.delete(m.id));
      renderMedia(_getVisibleMedia());
      syncMediaBulkBar();
    }

    // As ações do grupo reusam as em lote: selecionam o grupo, chamam a mesma
    // função que o botão da barra chama, e devolvem a seleção anterior. Assim
    // não existe uma segunda implementação de mover/excluir/publicar para
    // manter em dia.
    async function _comGrupoSelecionado(gid, fn) {
      const antes = [..._mediaSelected];
      _mediaSelected.clear();
      _mediaFiles.filter(m => m.group === gid).forEach(m => _mediaSelected.add(m.id));
      try {
        await fn();
      } finally {
        _mediaSelected.clear();
        // Só devolve o que ainda existe — restaurar um id recém-excluído
        // deixaria a barra contando um item fantasma.
        const vivos = new Set(_mediaFiles.map(m => m.id));
        antes.filter(id => vivos.has(id)).forEach(id => _mediaSelected.add(id));
        syncMediaBulkBar();
      }
    }

    function transcribeMediaGroup(gid) { closeAllDDs(); return _comGrupoSelecionado(gid, transcribeSelectedMedia); }
    function downloadMediaGroup(gid)   { closeAllDDs(); return _comGrupoSelecionado(gid, downloadSelectedMedia); }
    function deleteMediaGroup(gid)     { closeAllDDs(); return _comGrupoSelecionado(gid, deleteSelectedMedia); }
    function publishMediaGroup(gid, pub) { closeAllDDs(); return _comGrupoSelecionado(gid, () => publishSelectedMedia(pub)); }
    function moveMediaGroupToFolder(gid) {
      closeAllDDs();
      openFolderPicker(_mediaFiles.filter(m => m.group === gid).map(m => m.id), 'media');
    }

    function _linhaDeMidia(f, ehFilho) {
        const tr = document.createElement('tr');
        tr.dataset.id = f.file;
        const isActive = (f.status === 'processing' || f.status === 'queued');
        const isFailed = (f.status === 'error' || f.status === 'cancelled');
        // Show cancel option for in-flight downloads; failed/cancelled items get
        // a retry option; the regular file-management items only make sense
        // when there's actually a file on disk to download.
        const actionItems = isActive ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="pauseMediaDownload('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>
                  Pausar download
                </div>
                <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="cancelMediaDownload('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>
                  Cancelar download
                </div>` : f.status === 'paused' ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="resumeMediaDownload('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="5 3 19 12 5 21 5 3"/></svg>
                  Retomar download
                </div>
                <div class="dd-sep"></div>
                <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
                  Excluir Mídia Hospedada
                </div>` : `
                ${isFailed ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="retryMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>
                  Tentar novamente
                </div>
                <div class="dd-sep"></div>` : ''}
                ${f.on_disk && (f.type === 'video' || f.type === 'audio') ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="transcribeOneMedia('${jsAttr(f.id)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
                  ${f.is_transcribed && f.status === 'done' ? 'Transcrever de novo' : 'Transcrever'}
                </div>` : ''}
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="moveOneMediaToFolder('${jsAttr(f.id)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
                  Mover para pasta${f.folder ? ` (${esc(f.folder)})` : ''}
                </div>
                <div class="dd-sep"></div>
                ${f.on_disk ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                  Baixar só ${f.type === 'image' ? 'a imagem' : f.type === 'audio' ? 'o áudio' : 'o vídeo'}
                </div>
                ${f.transcript?.status === 'done' ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="baixarTranscricaoDaMidia('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
                  Baixar a transcrição…
                </div>` : ''}
                ${_temPacote(f) ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlMediaCompleto('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 8v13H3V8"/><path d="M1 3h22v5H1z"/><line x1="10" y1="12" x2="14" y2="12"/></svg>
                  Baixar tudo em ZIP (${_conteudoDoPacote(f)})
                </div>` : ''}
                ${_me.is_admin ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="compressOneMedia('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/></svg>
                  Comprimir para ocupar menos espaço
                </div>` : ''}
                <div class="dd-sep"></div>` : ''}
                ${_me.is_admin ? (f.visibility === 'public' ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="setMediaVisibility('${jsAttr(f.file)}', false)">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                  Tornar privado
                </div>` : `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="setMediaVisibility('${jsAttr(f.file)}', true)">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
                  Publicar na Área Pública
                </div>`) + '<div class="dd-sep"></div>' : ''}
                <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>
                  Excluir Mídia Hospedada
                </div>`;
        tr.innerHTML = `
          <td class="col-check"><input type="checkbox" class="checkbox" aria-label="Selecionar ${esc(f.name)}"
              ${_mediaSelected.has(f.id) ? 'checked' : ''} onclick="handleMediaCheckboxClick('${jsAttr(f.id)}', this, event)" /></td>
          <td>
            <div class="file-name-row">
              ${f.on_disk ? _fileTypeIconHtml(f.file) : ''}
              <div class="file-name">${esc(f.name)}</div>
            </div>
            ${((f.visibility === 'public' && _me.is_admin) || f.extras?.length || f.transcript) ? `
            <div class="file-tags">${(f.visibility === 'public' && _me.is_admin) ? `<span class="ftag ftag-public" title="Visível para os funcionários na Área Pública"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>Pública</span>` : ''}${_chipDeTranscricao(f)}${_chipsDeExtras(f)}</div>` : ''}
          </td>
          <td class="col-date" data-label="Enviado"><div class="file-date">${esc(f.date)}</div></td>
          <td class="col-dur" data-label="Duração"><div class="file-dur">${formatBytes(f.size_bytes)}</div></td>
          <td class="col-status" data-label="Status">${renderStatus(f.status, null)}</td>
          <td class="col-actions">
            <div class="action-wrap">
              <button type="button" class="dots-btn" aria-label="Ações" aria-haspopup="menu" aria-expanded="false" onclick="toggleDD('media-${jsAttr(f.id)}',this,event)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="19" r="1" fill="currentColor"/></svg>
              </button>
              <div class="dropdown" id="dd-media-${esc(f.id)}" role="menu">${actionItems}
              </div>
            </div>
          </td>`;
        if (ehFilho) {
          tr.classList.add('media-child-row');
          tr.dataset.group = f.group;
        }
        return tr;
      }

    function _linhaDeGrupo(g) {
      const tr = document.createElement('tr');
      tr.className = 'media-group-row';
      tr.dataset.group = g.id;
      const aberto = _mediaGruposAbertos.has(g.id);
      const marcados = g.itens.filter(i => _mediaSelected.has(i.id)).length;
      const bytes = g.itens.reduce((soma, i) => soma + (i.size_bytes || 0), 0);
      const comFoto = g.itens.filter(i => i.type === 'image').length;
      const resumo = comFoto === g.itens.length ? `${g.itens.length} imagens`
        : comFoto === 0 ? `${g.itens.length} arquivos`
        : `${g.itens.length} arquivos · ${comFoto} imagem${comFoto > 1 ? 'ns' : ''}`;
      const transcritiveis = g.itens.filter(i => i.on_disk && (i.type === 'video' || i.type === 'audio')).length;

      tr.innerHTML = `
        <td class="col-check"><input type="checkbox" class="checkbox" aria-label="Selecionar os ${g.itens.length} itens de ${esc(g.nome)}"
            ${marcados === g.itens.length ? 'checked' : ''} onclick="toggleMediaGroupAll('${jsAttr(g.id)}', this)" /></td>
        <td>
          <div class="file-name-row">
            <button type="button" class="group-twist${aberto ? ' expanded' : ''}"
                    aria-expanded="${aberto}" onclick="toggleMediaGroup('${jsAttr(g.id)}')"
                    aria-label="${aberto ? 'Recolher' : 'Expandir'} ${esc(g.nome)}">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>
            </button>
            <svg class="ficon-media" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="7" y="3" width="14" height="14" rx="2"/><path d="M3 7v12a2 2 0 0 0 2 2h12"/></svg>
            <div class="file-name">${esc(g.nome)}</div>
            <span class="folder-count" title="${esc(resumo)}">${g.itens.length}</span>
          </div>
          <div class="file-tags"><span class="ftag">${esc(resumo)}</span>${_chipsDeExtras(g.itens[0])}</div>
        </td>
        <td class="col-date" data-label="Enviado"><div class="file-date">${esc(g.itens[0].date || '')}</div></td>
        <td class="col-dur" data-label="Duração"><div class="file-dur">${formatBytes(bytes)}</div></td>
        <td class="col-status" data-label="Status">${renderStatus(_statusDoGrupo(g.itens), null)}</td>
        <td class="col-actions">
          <div class="action-wrap">
            <button type="button" class="dots-btn" aria-label="Ações do post" aria-haspopup="menu" aria-expanded="false" onclick="toggleDD('grupo-${jsAttr(g.id)}',this,event)">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="19" r="1" fill="currentColor"/></svg>
            </button>
            <div class="dropdown" id="dd-grupo-${esc(g.id)}" role="menu">
              ${transcritiveis ? `
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="transcribeMediaGroup('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
                Transcrever ${transcritiveis === g.itens.length ? 'tudo' : `os ${transcritiveis} com áudio`}
              </div>` : ''}
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="moveMediaGroupToFolder('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
                Mover tudo para pasta${g.itens[0].folder ? ` (${esc(g.itens[0].folder)})` : ''}
              </div>
              <div class="dd-sep"></div>
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="downloadMediaGroup('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                Baixar os ${g.itens.length} para o PC
              </div>
              ${_me.is_admin ? `
              <div class="dd-sep"></div>
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="publishMediaGroup('${jsAttr(g.id)}', true)">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
                Publicar tudo na Área Pública
              </div>
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="publishMediaGroup('${jsAttr(g.id)}', false)">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                Tornar tudo privado
              </div>` : ''}
              <div class="dd-sep"></div>
              <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteMediaGroup('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>
                Excluir o post inteiro (${g.itens.length})
              </div>
            </div>
          </div>
        </td>`;
      // Estado parcial: nem tudo marcado, nem nada — o checkbox precisa dizer isso.
      const cb = tr.querySelector('input[type="checkbox"]');
      if (cb) cb.indeterminate = marcados > 0 && marcados < g.itens.length;
      return tr;
    }

    function renderMedia(data) {
      const tbody = document.getElementById('media-tbody');
      const empty = document.getElementById('empty-media-state');
      const table = tbody.closest('table');
      tbody.innerHTML = '';

      if (!data.length) {
        table.style.display = 'none';
        empty.style.display = 'flex';
        return;
      }
      table.style.display = '';
      empty.style.display = 'none';

      _agruparMedia(data).forEach(g => {
        if (g.solo) { tbody.appendChild(_linhaDeMidia(g.solo, false)); return; }
        tbody.appendChild(_linhaDeGrupo(g));
        if (_mediaGruposAbertos.has(g.id)) {
          g.itens.forEach(f => tbody.appendChild(_linhaDeMidia(f, true)));
        }
      });
    }

    // ═══════════════════════════════════════════════════════════════
    //  MEDIA — SELEÇÃO EM LOTE
    // ═══════════════════════════════════════════════════════════════
    // Mesmo padrão do shift+click da tabela de Transcrições (handleCheckboxClick):
    // clicar com Shift estende a seleção do último item clicado até este,
    // aplicando o estado (marcar/desmarcar) do clique atual a todo o intervalo.
    let _lastCheckedMediaId = null;

    function handleMediaCheckboxClick(id, cb, ev) {
      ev.stopPropagation();
      const checked = cb.checked; // o clique nativo já alternou o estado
      if (ev.shiftKey && _lastCheckedMediaId && _lastCheckedMediaId !== id) {
        const visible = _getVisibleMedia();
        const a = visible.findIndex(m => m.id === _lastCheckedMediaId);
        const b = visible.findIndex(m => m.id === id);
        if (a !== -1 && b !== -1) {
          const [lo, hi] = a < b ? [a, b] : [b, a];
          for (let i = lo; i <= hi; i++) {
            const mid = visible[i].id;
            checked ? _mediaSelected.add(mid) : _mediaSelected.delete(mid);
          }
          // Shift+click em alguns browsers também seleciona texto da página — limpa.
          try { window.getSelection().removeAllRanges(); } catch {}
          renderMedia(visible);
          syncMediaBulkBar();
          _lastCheckedMediaId = id;
          return;
        }
      }
      checked ? _mediaSelected.add(id) : _mediaSelected.delete(id);
      _lastCheckedMediaId = id;
      syncMediaBulkBar();
    }

    function toggleMediaAll(cb) {
      const visible = _getVisibleMedia();
      visible.forEach(m => cb.checked ? _mediaSelected.add(m.id) : _mediaSelected.delete(m.id));
      renderMedia(visible);
      syncMediaBulkBar();
    }

    function _selectedVisibleMediaIds() {
      const visible = _getVisibleMedia();
      return visible.filter(m => _mediaSelected.has(m.id)).map(m => m.id);
    }

    function syncMediaBulkBar() {
      const bar = document.getElementById('media-bulk-bar');
      if (!bar) return;
      const visible = _getVisibleMedia();
      const visibleIds = _selectedVisibleMediaIds();
      const count = visibleIds.length;
      document.getElementById('media-bulk-count').textContent =
        `${count} selecionado${count !== 1 ? 's' : ''}`;
      bar.classList.toggle('show', count > 0);
      const headCb = document.getElementById('media-check-all');
      if (headCb) {
        headCb.checked = count === visible.length && visible.length > 0;
        headCb.indeterminate = count > 0 && count < visible.length;
      }
    }

    async function retrySelectedMedia() {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) return;
      const retryable = ids
        .map(id => _mediaFiles.find(m => m.id === id))
        .filter(m => m && (m.status === 'error' || m.status === 'cancelled'));
      if (!retryable.length) {
        showToast('Nenhum selecionado está com erro ou cancelado.', 'error');
        return;
      }
      const skipped = ids.length - retryable.length;
      const ok = await showConfirm({
        title: `Tentar novamente ${retryable.length} ${retryable.length === 1 ? 'item' : 'itens'}?`,
        message: 'Refaz o download (ou a transcrição, se era esse o pedido original) com a mesma URL.' +
          (skipped ? ` ${skipped} selecionado${skipped === 1 ? '' : 's'} não está${skipped === 1 ? '' : 'ão'} ` +
                     `com erro e será${skipped === 1 ? '' : 'ão'} ignorado${skipped === 1 ? '' : 's'}.` : ''),
        confirmText: 'Tentar novamente',
      });
      if (!ok) return;
      try {
        const fd = new FormData();
        fd.append('files', JSON.stringify(retryable.map(m => m.file)));
        const res = await fetch('/api/retry-batch', { method: 'POST', body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { showToast(data.detail || 'Erro ao tentar novamente.', 'error'); return; }
        showToast(
          `${data.submitted}/${data.total} reenviado(s)` +
          (data.failed ? `, ${data.failed} falhou(aram).` : '.'),
          'success');
        retryable.forEach(m => _mediaSelected.delete(m.id));
        await loadMedia();
      } catch {
        showToast('Erro de rede ao tentar novamente.', 'error');
      }
    }

    // Baixa os originais selecionados num ZIP só. Disparar um download por
    // arquivo não serve aqui: o navegador bloqueia downloads múltiplos
    // automáticos após os primeiros, e a seleção chegaria incompleta sem aviso.
    async function downloadSelectedMedia() {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) return;
      // Só o que está fisicamente no disco — o mesmo critério que decide se o
      // menu de cada linha mostra "Baixar Original". Itens em download ou que
      // falharam entram na seleção pelos outros botões (ex.: "Tentar novamente").
      const byId = new Map(_mediaFiles.map(m => [m.id, m]));
      const prontos = ids.filter(id => byId.get(id)?.on_disk);
      if (!prontos.length) {
        showToast('Nenhum dos itens selecionados está disponível para download.', 'error');
        return;
      }
      const ignorados = ids.length - prontos.length;

      const btns = document.querySelectorAll('#media-bulk-bar .bulk-btn');
      btns.forEach(b => b.disabled = true);
      showToast(`Preparando ZIP com ${prontos.length} arquivo(s)…`, '');
      try {
        const fd = new FormData();
        fd.append('files', JSON.stringify(prontos));
        const res = await fetch('/api/download-media-zip', { method: 'POST', body: fd });
        if (!res.ok) {
          let msg = 'Não foi possível montar o ZIP.';
          try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
          showToast(msg, 'error');
          return;
        }
        // O ZIP pode ter centenas de MB; blob + objectURL evita uma segunda ida
        // ao servidor (que window.location faria, remontando tudo do zero).
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = 'midias_selecionadas.zip';
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        showToast(
          `${prontos.length} arquivo(s) baixado(s) em ZIP — com legenda, métricas ` +
          `e capa de quem foi salvo com metadados` +
          (ignorados ? ` · ${ignorados} sem original no disco` : '') + '.',
          'success');
      } catch {
        showToast('Erro de rede ao baixar.', 'error');
      } finally {
        btns.forEach(b => b.disabled = false);
      }
    }

    async function deleteSelectedMedia() {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) return;
      const count = ids.length;
      const ok = await showConfirm({
        title: `Excluir ${count} arquivo${count === 1 ? '' : 's'}`,
        message: 'Os arquivos físicos serão removidos do cofre local e não poderão mais ser re-baixados ou re-transcritos. As transcrições já feitas continuam salvas.',
        confirmText: 'Excluir',
        danger: true,
      });
      if (!ok) return;
      try {
        const fd = new FormData();
        fd.append('files', ids.join(','));
        const res = await fetch('/api/media/cleanup', { method: 'POST', body: fd });
        if (!res.ok) {
          let msg = 'Erro ao excluir.';
          try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
          showToast(msg, 'error');
          return;
        }
        const data = await res.json();
        ids.forEach(id => _mediaSelected.delete(id));
        await loadMedia();
        showToast(
          `${data.deleted} arquivo${data.deleted !== 1 ? 's' : ''} excluído(s)` +
          (data.failed?.length ? `, ${data.failed.length} falhou(aram)` : '') + '.',
          'success');
      } catch {
        showToast('Erro ao excluir.', 'error');
      }
    }

    // ── Publicar/despublicar mídia (Biblioteca de Mídia) ──
    // Um vídeo baixado que nunca foi transcrito só existe em media.json, então
    // precisa de um caminho próprio para entrar na Área Pública. O endpoint é o
    // mesmo e atualiza os dois catálogos.
    async function setMediaVisibility(filename, makePublic) {
      closeAllDDs();
      const f = _mediaFiles.find(m => m.file === filename);
      if (makePublic) {
        const ok = await showConfirm({
          title: 'Publicar para os funcionários',
          message: `"${f?.name || filename}" passa a aparecer na Área Pública — quem tem a `
                 + 'senha de acesso vai poder assistir e baixar este arquivo.',
          confirmText: 'Publicar',
        });
        if (!ok) return;
      }
      try {
        await _applyVisibility([filename], makePublic);
        await loadMedia();
        showToast(makePublic ? 'Publicado na Área Pública.' : 'Mídia voltou a ser privada.', 'success');
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    async function publishSelectedMedia(makePublic) {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) { showToast('Selecione ao menos um arquivo.', 'error'); return; }
      const ok = await showConfirm({
        title: makePublic ? 'Publicar para os funcionários' : 'Tornar privado',
        message: makePublic
          ? `${ids.length} arquivo(s) passam a ficar disponíveis para quem tem a senha de acesso.`
          : `${ids.length} arquivo(s) saem da Área Pública e voltam a ser visíveis só para você.`,
        confirmText: makePublic ? 'Publicar' : 'Tornar privado',
      });
      if (!ok) return;
      try {
        const res = await _applyVisibility(ids, makePublic);
        _mediaSelected.clear();
        await loadMedia();
        showToast(`${res.changed} ${res.changed === 1 ? 'item atualizado' : 'itens atualizados'}.`, 'success');
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    // Cancel a download-only or URL→transcribe task via the same /api/transcribe/{tid}
    // endpoint (which is task-type agnostic on the backend).
    async function cancelMediaDownload(filename) {
      closeAllDDs();
      try {
        // Resolve task_id from active tasks (download-only doesn't store task_id in media.json)
        const res = await fetch('/api/active-tasks');
        const tasks = await res.json();
        let taskId = null;
        for (const [tid, t] of Object.entries(tasks)) {
          if (t.filename === filename) { taskId = tid; break; }
        }
        if (!taskId) {
          showToast('Tarefa não está mais ativa (já terminou?).', 'error');
          loadMedia();
          return;
        }
        const ok = await showConfirm({
          title: 'Cancelar download',
          message: 'O download em andamento será interrompido. O arquivo parcial é descartado.',
          confirmText: 'Cancelar download',
          cancelText: 'Continuar',
          danger: true,
        });
        if (!ok) return;
        const r = await fetch(`/api/transcribe/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
        if (!r.ok) { showToast('Não foi possível cancelar.', 'error'); return; }
        _stopPoll(taskId);
        await loadMedia();
        showToast('Download cancelado.', '');
      } catch {
        showToast('Erro de rede ao cancelar.', 'error');
      }
    }

    async function retryMediaFile(filename) {
      closeAllDDs();
      try {
        const res = await fetch(`/api/retry/${encodeURIComponent(filename)}`, { method: 'POST' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { showToast(data.detail || 'Erro ao tentar novamente.', 'error'); return; }
        showToast('Reenviado — acompanhe o progresso na lista.', 'success');
        await loadMedia();
      } catch {
        showToast('Erro de rede ao tentar novamente.', 'error');
      }
    }

    async function deleteMediaFile(filename) {
      const ok = await showConfirm({
        title: 'Excluir mídia original',
        message: 'O arquivo físico será removido do cofre local e não poderá mais ser re-baixado ou re-transcrito. Espaço em disco será liberado.',
        confirmText: 'Excluir mídia',
        danger: true
      });
      if (!ok) return;
      try {
        const res = await fetch(`/api/delete-media/${encodeURIComponent(filename)}`, { method: 'DELETE' });
        if (!res.ok) {
          let msg = 'Erro ao remover mídia.';
          try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
          showToast(msg, 'error');
          return;
        }
        showToast('Mídia original excluída', 'success');
        loadMedia();
      } catch (e) {
        showToast('Erro ao remover', 'error');
      }
    }

// ═══════════════════════════════════════════════════════════════
//  COMPRESSÃO DE MÍDIA — reduz o tamanho sem perder o arquivo
// ═══════════════════════════════════════════════════════════════
// Admin-only: reescreve arquivos do acervo (inclusive privados) e, com
// "substituir", é irreversível para quem só tinha aquela cópia.
const _COMPRESS_PRESET_KEY = 'wt:compress-preset';

// Comprimir UM arquivo, direto do menu da linha. É o caminho que a maioria
// usa: ninguém deveria precisar descobrir que existe uma barra de seleção em
// massa para conseguir comprimir um vídeo.
async function compressOneMedia(filename) {
  closeAllDDs();
  await _compressFiles([filename]);
}

// Comprimir os selecionados (barra de ações em massa).
async function compressSelectedMedia() {
  // Mesma fonte que excluir/publicar/retentar usam: só o que está VISÍVEL no
  // filtro atual. Com Array.from(_mediaSelected) a compressão pegava também
  // itens escondidos pelo filtro — divergente do resto da barra de ações.
  const files = (typeof _selectedVisibleMediaIds === 'function')
    ? _selectedVisibleMediaIds()
    : Array.from(_mediaSelected);
  if (!files.length) return;
  await _compressFiles(files);
}

// Núcleo compartilhado pelos dois caminhos, para não haver duas experiências
// diferentes de compressão dependendo de onde o usuário clicou.
async function _compressFiles(files) {
  // Só faz sentido para áudio/vídeo — nunca some com a seleção em silêncio.
  const alvos = files.filter(f => {
    const t = _fileTypeFor(f);
    return t === 'video' || t === 'audio';
  });
  if (!alvos.length) {
    showToast('Só é possível comprimir áudio ou vídeo.', 'error');
    return;
  }

  let caps;
  try {
    caps = await (await fetch('/api/compress/capabilities')).json();
  } catch {
    showToast('Não foi possível falar com o servidor.', 'error');
    return;
  }
  if (!caps.available) {
    await showAlert({
      title: 'FFmpeg não encontrado',
      message: 'A compressão precisa do FFmpeg instalado nesta máquina. '
             + 'Instale com "brew install ffmpeg" e tente de novo.',
    });
    return;
  }

  // Estimativa real do primeiro arquivo — dá ao usuário uma noção concreta do
  // ganho antes de ele confirmar uma operação que reescreve arquivos.
  let previa = '';
  try {
    const saved = localStorage.getItem(_COMPRESS_PRESET_KEY) || 'medio';
    const r = await fetch(`/api/compress/plan/${encodeURIComponent(alvos[0])}?preset=${encodeURIComponent(saved)}`);
    if (r.ok) {
      const p = await r.json();
      previa = p.worth_it
        ? `\n\nExemplo (${alvos[0]}): ${_formatBytes(p.size_bytes)} → cerca de `
          + `${_formatBytes(p.estimated_bytes)} (~${p.estimated_saving_pct}% menor).`
        : `\n\nObservação: "${alvos[0]}" já está compacto e será mantido como está.`;
    }
  } catch { /* estimativa é um extra — segue sem ela */ }

  const preset = await showChoice({
    title: `Comprimir ${alvos.length} ${alvos.length === 1 ? 'arquivo' : 'arquivos'}`,
    message: 'Escolha o nível. O arquivo original é substituído pelo comprimido — '
           + 'quem já tinha baixado não é afetado, mas no servidor fica só a versão nova.'
           + (caps.hw_h264 ? ' Este Mac comprime por hardware, então costuma ser rápido.' : '')
           + previa,
    choices: (caps.presets || []).map(p => ({
      value: p.id,
      label: p.label,
      danger: p.id === 'forte',
    })),
  });
  if (!preset) return;

  try { localStorage.setItem(_COMPRESS_PRESET_KEY, preset); } catch {}

  const fd = new FormData();
  fd.append('files', alvos.join(','));
  fd.append('preset', preset);
  fd.append('replace', 'true');
  try {
    const r = await fetch('/api/compress', { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível comprimir.', 'error'); return; }
    showToast(`Comprimindo ${d.count} ${d.count === 1 ? 'arquivo' : 'arquivos'}…`, 'success');
    // Sem este aviso o usuário achava que TODOS foram enviados: os que estavam
    // baixando/transcrevendo são pulados de propósito (comprimir durante uma
    // transcrição deixava o item preso em "processando").
    if (d.skipped_active && d.skipped_active.length) {
      showToast(`${d.skipped_active.length} arquivo(s) em uso agora não foram comprimidos. `
              + `Tente de novo quando terminarem.`, '');
    }
    // Cada arquivo tem sua própria task — acompanha todas.
    (d.started || []).forEach(s => pollCompression(s.task_id, s.file));
  } catch {
    showToast('Erro de rede ao iniciar a compressão.', 'error');
  }
}

function pollCompression(taskId, filename) {
  if (_activePolls[taskId]) return;
  _activePolls[taskId] = setInterval(async () => {
    try {
      const res = await fetch(`/api/progress/${taskId}`);
      if (!res.ok) { _stopPoll(taskId); return; }
      const d = await res.json();
      _updateRowStatus(filename, d.status, d.progress || 0, d.phase, d.phase_progress);

      if (d.status === 'done') {
        _stopPoll(taskId);
        if (d.skipped) {
          showToast(`"${filename}": ${d.message || 'mantido como estava'}.`, '');
        } else {
          showToast(`"${filename}" comprimido — ${_formatBytes(d.saved_bytes || 0)} liberados `
                  + `(${d.saved_pct}% menor).`, 'success');
        }
        if (typeof loadMedia === 'function') loadMedia();
        loadStats();
      } else if (d.status === 'error') {
        _stopPoll(taskId);
        showToast(`Falha ao comprimir "${filename}": ${d.error || 'erro'}`, 'error');
        if (typeof loadMedia === 'function') loadMedia();
      } else if (d.status === 'cancelled') {
        _stopPoll(taskId);
        if (typeof loadMedia === 'function') loadMedia();
      }
    } catch { /* blip de rede */ }
  }, 900);
}

// ═══════════════════════════════════════════════════════════════
//  PAUSAR / RETOMAR DOWNLOAD
// ═══════════════════════════════════════════════════════════════
// Vale só para download: uma transcrição é uma única chamada ao Whisper que
// não dá para interromper no meio — para ela existe o cancelar.
// Resolve o task_id a partir do nome do arquivo: media.json não guarda esse id
// (mesmo caminho que cancelMediaDownload já usava).
async function _taskIdForMediaFile(filename, includePaused) {
  const url = '/api/active-tasks' + (includePaused ? '?include_paused=true' : '');
  const res = await fetch(url);
  if (!res.ok) return null;
  const tasks = await res.json();
  for (const [tid, t] of Object.entries(tasks)) {
    if (t.filename === filename) return tid;
  }
  return null;
}

async function pauseMediaDownload(filename) {
  closeAllDDs();
  try {
    const taskId = await _taskIdForMediaFile(filename, false);
    if (!taskId) {
      showToast('Este download não está mais ativo.', 'error');
      loadMedia();
      return;
    }
    await pauseDownload(taskId);
    setTimeout(loadMedia, 1200);
  } catch {
    showToast('Erro de rede ao pausar.', 'error');
  }
}

async function resumeMediaDownload(filename) {
  closeAllDDs();
  try {
    const taskId = await _taskIdForMediaFile(filename, true);
    if (!taskId) {
      // Depois de um restart do servidor a task some da memória; o arquivo
      // parcial continua no disco, então reenviar a URL reaproveita o que já veio.
      showToast('Este download não está mais na fila do servidor. '
              + 'Use "Tentar novamente" para retomar.', 'error');
      loadMedia();
      return;
    }
    await resumeDownload(taskId, null);
    setTimeout(loadMedia, 1500);
    const iv = setInterval(loadMedia, 5000);
    setTimeout(() => clearInterval(iv), 120000);
  } catch {
    showToast('Erro de rede ao retomar.', 'error');
  }
}

async function pauseDownload(taskId) {
  try {
    const r = await fetch(`/api/transcribe/${encodeURIComponent(taskId)}/pause`, { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível pausar.', 'error'); return; }
    showToast(d.message || 'Pausando…', '');
  } catch {
    showToast('Erro de rede ao pausar.', 'error');
  }
}

async function resumeDownload(taskId, filename) {
  try {
    const r = await fetch(`/api/transcribe/${encodeURIComponent(taskId)}/resume`, { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível retomar.', 'error'); return; }
    showToast(d.message || 'Retomando…', 'success');
    if (filename) pollProgressForRow(taskId, filename);
  } catch {
    showToast('Erro de rede ao retomar.', 'error');
  }
}

// ── Biblioteca: transcrever e organizar o que já está no disco ──
// O arquivo já foi baixado; só falta passar pelo Whisper. Antes disso não
// havia caminho: o jeito era baixar de novo pela aba de Transcrições.
async function transcribeSelectedMedia() {
  const ids = _selectedVisibleMediaIds();
  if (!ids.length) return;

  const itens = ids.map(id => _mediaFiles.find(m => m.id === id)).filter(Boolean);
  // Imagem não tem áudio, e o que não está no disco não tem o que transcrever.
  const alvos   = itens.filter(m => m.on_disk && (m.type === 'video' || m.type === 'audio'));
  const fora    = itens.length - alvos.length;
  const jaFeito = alvos.filter(m => m.is_transcribed && m.status === 'done').length;

  if (!alvos.length) {
    showToast('Selecione áudio ou vídeo que ainda esteja no disco.', 'error');
    return;
  }

  const escolha = await showChoice({
    title: `Transcrever ${alvos.length} ${alvos.length === 1 ? 'arquivo' : 'arquivos'}`,
    message: 'O arquivo já está aqui — nada será baixado de novo.'
      + (jaFeito ? ` ${jaFeito} já tem transcrição e será refeita.` : '')
      + (fora ? ` ${fora} da seleção não é áudio/vídeo e fica de fora.` : '')
      + ' Escolha o modelo:',
    iconKind: 'info',
    choices: [
      { value: 'turbo', label: 'Turbo', description: 'Rápido — recomendado',
        icon: `<polyline points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>` },
      { value: 'mlx-turbo', label: 'Turbo MLX', description: 'Mesma qualidade do Turbo, ~3× mais rápido no Mac',
        icon: `<polyline points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>` },
      { value: 'medium', label: 'Medium', description: 'Meio-termo entre velocidade e precisão',
        icon: `<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>` },
      { value: 'large-v3', label: 'Large-v3', description: 'Máxima precisão, bem mais lento',
        icon: `<polygon points="12 2 15 9 22 9 16 13 18 21 12 17 6 21 8 13 2 9 9 9 12 2"/>` },
    ],
  });
  if (!escolha) return;

  const temVideo = alvos.some(m => m.type === 'video');
  const objetivo = await showChoice({
    title: 'O que você quer?',
    message: 'Para editar, as palavras ganham o tempo exato e o original fica protegido da limpeza até você encerrar a edição.',
    iconKind: 'info',
    choices: [
      { value: 'transcrever', label: 'Só a transcrição', description: 'Texto, legenda e tempos',
        icon: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>` },
      { value: 'editar', label: temVideo ? 'Transcrever e editar o vídeo' : 'Transcrever e editar o áudio',
        description: 'Já deixa pronto para cortar pelo texto, mantendo os respiros',
        icon: `<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><line x1="20" y1="4" x2="8.12" y2="15.88"/><line x1="14.47" y1="14.48" x2="20" y2="20"/><line x1="8.12" y1="8.12" x2="12" y2="12"/>` },
    ],
  });
  if (!objetivo) return;

  try {
    const fd = new FormData();
    fd.append('files', alvos.map(m => m.file).join('\n'));
    fd.append('model', escolha);
    fd.append('language', 'pt');
    if (objetivo === 'editar') _anexarEdicao(fd, { perfil: 'adin', ia: true });
    else fd.append('objetivo', 'transcrever');   // escolha explícita: tira um pedido antigo
    const r = await fetch('/api/transcribe-existing', { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível transcrever.', 'error'); return; }

    let msg = `${d.count} ${d.count === 1 ? 'arquivo enviado' : 'arquivos enviados'} para transcrição.`;
    if (d.ignorados?.length) msg += ` ${d.ignorados.length} ignorado(s): ${d.ignorados[0].motivo}.`;
    _mediaSelected.clear();
    // O progresso vive em /transcricoes — leva o usuário para onde a coisa
    // acontece, em vez de deixá-lo olhando uma lista que não muda. O toast
    // sobrevive à navegação e os polls voltam pelo resumeActivePolling do boot.
    flashToast(msg, 'success');
    goToPage('transcricoes');
  } catch {
    showToast('Erro de rede ao enviar para transcrição.', 'error');
  }
}

// Mover mídia para pasta: reusa o mesmo seletor da aba de Transcrições.
function moveSelectedMediaToFolder() {
  const ids = _selectedVisibleMediaIds();
  if (!ids.length) return;
  openFolderPicker(ids, 'media');
}

// Versões de um item só, para o menu da linha — reusam o caminho em lote.
async function transcribeOneMedia(id) {
  closeAllDDs();
  const antes = new Set(_mediaSelected);
  _mediaSelected.clear(); _mediaSelected.add(id);
  try { await transcribeSelectedMedia(); }
  finally { _mediaSelected.clear(); antes.forEach(x => _mediaSelected.add(x)); }
}

function moveOneMediaToFolder(id) {
  closeAllDDs();
  openFolderPicker([id], 'media');
}

// Abre a página: carrega a lista e, vindo de "abrir na Biblioteca"
// (/biblioteca?item=<arquivo>), abre o grupo do item, rola até a linha e a destaca.
PAGE_INIT = async () => {
  await loadMedia();
  const params = new URLSearchParams(location.search);
  const file = params.get('item');
  if (!file) return;
  // Tira o ?item da URL para o F5 não repetir o destaque.
  try {
    params.delete('item');
    const qs = params.toString();
    history.replaceState(null, '', location.pathname + (qs ? '?' + qs : '') + location.hash);
  } catch { /* URL inválida: ignora */ }
  const item = _mediaFiles.find(m => m.file === file);
  if (!item) { showToast('Este item não está mais na Biblioteca.', 'error'); return; }
  // Se pertence a um post, abre o grupo — senão a linha existe nos dados
  // mas não na tela, e o destaque não teria onde acontecer.
  if (item.group) _mediaGruposAbertos.add(item.group);
  renderMedia(_getVisibleMedia());
  const tr = document.querySelector(`#media-tbody tr[data-id="${CSS.escape(file)}"]`);
  if (!tr) return;
  tr.scrollIntoView({ block: 'center', behavior: 'smooth' });
  tr.classList.add('row-destacada');
  setTimeout(() => tr.classList.remove('row-destacada'), 2200);
};
