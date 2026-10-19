// ═══════════════════════════════════════════════════════════════
//  DOWNLOAD AVANÇADO — aba dedicada (sidebar): áudio/vídeo, playlist inteira,
//  legendas, metadados e thumbnail embutidos, faixa de áudio por idioma.
// ═══════════════════════════════════════════════════════════════
function setAdvType(type) {
  ['auto', 'video', 'audio', 'image'].forEach(t => {
    const btn = document.getElementById('adv-type-' + t);
    if (!btn) return;
    btn.setAttribute('aria-selected', t === type);
    btn.tabIndex = t === type ? 0 : -1;
  });
  const ehImagem = type === 'image';
  const ehAuto   = type === 'auto';
  // No modo automático o tipo de cada link só é conhecido na hora do download,
  // então escolher qualidade de vídeo ou formato de áudio aqui não faria
  // sentido — some com o que depende do tipo e mantém o essencial.
  const semOpcoesDeTipo = ehImagem || ehAuto;

  // Qualidade não se aplica do mesmo jeito a áudio — troca as opções do select.
  // Para imagem não existe escolha de qualidade: o arquivo é o que está lá.
  //
  // O select é reescrito SEMPRE, inclusive quando fica escondido. Antes ele só
  // era reescrito no ramo visível, então o valor da escolha anterior continuava
  // lá dentro e ia no formulário: escolher "Menor Espaço" em Áudio e trocar
  // para Automático enviava `worst` — e se o auto detectasse vídeo, o pedido
  // virava justamente o contrário, a maior qualidade disponível.
  const q = document.getElementById('adv-quality-select');
  const qWrap = q?.closest('div');
  if (qWrap) qWrap.style.display = semOpcoesDeTipo ? 'none' : '';
  if (q) {
    const anterior = q.value;
    // No modo automático o tipo só é conhecido no servidor; as opções de vídeo
    // (as alturas) são as que valem lá, então é esta lista que fica.
    q.innerHTML = type === 'audio'
      ? `<option value="best">Melhor Original</option>
         <option value="worst">Menor Espaço</option>`
      : `<option value="best">Melhor (Máxima)</option>
         <option value="1080p">1080p</option>
         <option value="720p">720p</option>
         <option value="480p">480p</option>`;
    // Mantém a escolha se ela ainda existir na lista nova; senão, volta ao
    // padrão em vez de deixar um valor órfão selecionado.
    q.value = [...q.options].some(o => o.value === anterior) ? anterior : 'best';
  }

  // Faixa de áudio (dublagem) só existe em vídeo/áudio.
  const langWrap = document.getElementById('adv-audio-lang')?.closest('div');
  if (langWrap) langWrap.style.display = semOpcoesDeTipo ? 'none' : '';

  // Formato de saída: cada tipo mostra só o seu seletor (container de vídeo
  // não significa nada para áudio, e vice-versa; imagem não tem nenhum).
  const contWrap  = document.getElementById('adv-container-wrap');
  const audioWrap = document.getElementById('adv-audioformat-wrap');
  if (contWrap)  contWrap.style.display  = type === 'video' ? '' : 'none';
  if (audioWrap) audioWrap.style.display = type === 'audio' ? '' : 'none';

  // Os interruptores abaixo dependem de mídia com faixas/metadados. Numa
  // imagem não há legenda, capítulo, capa nem playlist para buscar — some com
  // eles em vez de deixar controles que não fazem nada.
  const opcoes = document.querySelector('.adv-options');
  if (opcoes) opcoes.style.display = ehImagem ? 'none' : '';   // no auto os toggles seguem valendo

  // Legendas só existem embutidas em vídeo — em áudio não há onde colocá-las,
  // então desliga e trava o toggle pra não gerar um .srt órfão no disco.
  const subsToggle = document.getElementById('adv-subs-toggle');
  const subsRow    = subsToggle?.closest('.toggle-row');
  if (subsToggle) {
    // Legenda não existe em áudio nem em imagem, mas no modo AUTOMÁTICO o tipo
    // só é conhecido na hora do download — travar aqui impedia marcar legendas
    // no modo padrão da tela. O backend já ignora a opção no que não for vídeo.
    const podeLegenda = (type === 'video' || ehAuto);
    subsToggle.disabled = !podeLegenda;
    if (!podeLegenda && subsToggle.checked) {
      subsToggle.checked = false;
      _toggleAdvSubOptions();
    }
    subsRow?.classList.toggle('toggle-row-disabled', !podeLegenda);
    const sub = subsRow?.querySelector('.toggle-sub');
    if (sub) {
      sub.textContent = type === 'video'
        ? 'Embutidas no vídeo e salvas como .srt ao lado dele — dá para ler e baixar pela Biblioteca'
        : ehAuto
        ? 'Embutidas e salvas como .srt — aplicadas nos links que forem vídeo'
        : 'Só disponível para vídeo';
    }
  }

  // Rótulo e exemplo acompanham o tipo: pedir "URL do vídeo" enquanto o modo
  // é imagem confunde quem só olha o campo.
  const rotulo = document.getElementById('adv-url-label');
  if (rotulo) {
    rotulo.textContent = ehAuto ? 'Endereço (vídeo, áudio, imagem ou playlist)'
      : ehImagem ? 'Endereço da imagem ou do post'
      : (type === 'audio' ? 'URL do áudio ou playlist' : 'URL do vídeo, áudio ou playlist');
  }
  const campo = document.getElementById('adv-url-input');
  if (campo) {
    campo.placeholder = ehImagem
      ? 'https://site.com/foto.jpg ou https://instagram.com/p/...'
      : 'https://youtube.com/watch?v=... ou link de playlist';
  }

  // O texto de ajuda muda conforme o tipo. Vale tanto o endereço do arquivo
  // quanto o do post: um carrossel vira vários arquivos na Biblioteca.
  const dica = document.getElementById('adv-url-hint');
  if (dica) {
    dica.textContent = ehAuto
      ? 'Descobre sozinho se cada link é vídeo, áudio ou imagem — pode misturar '
      + 'tipos diferentes na mesma lista. Post com carrossel vem inteiro.'
      : ehImagem
      ? 'Vale o endereço direto do arquivo (.jpg, .png, .webp…) ou o link do post. '
      + 'Se for um carrossel, todas as fotos vêm juntas, numeradas.'
      : '';
    dica.style.display = (ehAuto || ehImagem) ? '' : 'none';
  }
}

function _toggleAdvSubOptions() {
  const on = document.getElementById('adv-subs-toggle').checked;
  document.getElementById('adv-subs-options').style.display = on ? 'block' : 'none';
}

function setAdvUrlMode(mode) {
  ['single', 'batch'].forEach(m => {
    const btn = document.getElementById('adv-urlmode-' + m);
    btn.setAttribute('aria-selected', m === mode);
    btn.tabIndex = m === mode ? 0 : -1;
  });
  document.getElementById('adv-url-single-wrap').style.display = mode === 'single' ? '' : 'none';
  document.getElementById('adv-url-batch-wrap').style.display  = mode === 'batch'  ? '' : 'none';
  const sub = document.getElementById('adv-playlist-sub');
  if (sub) {
    sub.textContent = mode === 'batch'
      ? 'Cada link colado que for playlist/canal também é expandido — baixa cada vídeo (até 100 por link), um item por vídeo na Biblioteca'
      : 'A URL é de uma playlist/canal — baixa cada vídeo (até 100), um item por vídeo na Biblioteca';
  }
}

function _updateAdvBatchCount() {
  const urls = _extractUrlsFromText(document.getElementById('adv-urls-batch').value);
  const summary = document.getElementById('adv-batch-summary');
  const count   = document.getElementById('adv-batch-count');
  if (!urls.length) { summary.style.display = 'none'; return; }
  summary.style.display = 'block';
  count.textContent = urls.length;
}

async function submitAdvancedDownload() {
  const isBatch = document.getElementById('adv-urlmode-batch').getAttribute('aria-selected') === 'true';

  let singleUrl = '', batchUrls = [];
  if (isBatch) {
    batchUrls = _extractUrlsFromText(document.getElementById('adv-urls-batch').value);
    if (!batchUrls.length) { showToast('Cole ao menos uma URL (uma por linha).', 'error'); return; }
  } else {
    singleUrl = document.getElementById('adv-url-input').value.trim();
    if (!singleUrl) { showToast('Cole uma URL primeiro.', 'error'); return; }
    if (!/^https?:\/\//i.test(singleUrl)) { showToast('URL inválida — use http:// ou https://', 'error'); return; }
  }

  const mediaType   = ['auto', 'video', 'audio', 'image'].find(t =>
    document.getElementById('adv-type-' + t)?.getAttribute('aria-selected') === 'true') || 'auto';
  const quality     = document.getElementById('adv-quality-select').value;
  const audioLang   = document.getElementById('adv-audio-lang').value.trim();
  const isPlaylist  = document.getElementById('adv-playlist-toggle').checked;
  const subtitles   = document.getElementById('adv-subs-toggle').checked;
  const subLangs    = document.getElementById('adv-sub-langs').value.trim() || 'pt,en';
  const autoSubs    = document.getElementById('adv-auto-subs').checked;
  const metadata    = document.getElementById('adv-metadata-toggle').checked;
  const thumbnail   = document.getElementById('adv-thumb-toggle').checked;

  const btn = document.getElementById('adv-download-btn');

  if (!isBatch && isPlaylist) {
    // Um único link: resolve primeiro pra mostrar quantos vídeos foram
    // encontrados e pedir confirmação antes de disparar tudo de uma vez.
    // (No modo lote isso exigiria 1 resolve por link — o backend já aplica
    // um teto de segurança total, então a confirmação abaixo cobre esse caso.)
    btn.disabled = true;
    let info;
    try {
      const r = await fetch('/api/resolve-playlist', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: singleUrl }),
      });
      info = await r.json().catch(() => ({}));
      if (!r.ok) { showToast(info.detail || 'Erro ao ler a playlist.', 'error'); return; }
    } catch {
      showToast('Erro de rede ao ler a playlist.', 'error');
      return;
    } finally {
      btn.disabled = false;
    }
    if (!info.is_playlist || info.count <= 1) {
      showToast('Essa URL não parece ser uma playlist — baixando como um único item.', '');
    } else {
      const ok = await showConfirm({
        title: `Baixar ${info.count} vídeo${info.count === 1 ? '' : 's'}?`,
        message: `${info.playlist_title ? `Playlist "${info.playlist_title}" — ` : ''}` +
          `${info.count} vídeo${info.count === 1 ? '' : 's'} encontrado${info.count === 1 ? '' : 's'}` +
          (info.truncated ? ' (limite de 100 por vez — o restante fica de fora).' : '.') +
          ' Cada um vira um item separado no Repositório de Mídia.',
        confirmText: 'Baixar todos',
      });
      if (!ok) return;
    }
  } else if (isBatch) {
    const ok = await showConfirm({
      title: `Baixar ${batchUrls.length} link${batchUrls.length === 1 ? '' : 's'}?`,
      message: `${batchUrls.length} URL${batchUrls.length === 1 ? '' : 's'} detectada${batchUrls.length === 1 ? '' : 's'}` +
        (isPlaylist ? ' — cada uma que for playlist/canal expande em vários vídeos.' : '.') +
        ' Cada resultado vira um item separado no Repositório de Mídia.',
      confirmText: 'Baixar todos',
    });
    if (!ok) return;
  }

  btn.disabled = true;
  const origLabel = btn.innerHTML;
  btn.innerHTML = 'Enviando…';
  try {
    const fd = new FormData();
    if (isBatch) fd.append('urls', batchUrls.join('\n'));
    else fd.append('url', singleUrl);
    fd.append('media_type', mediaType);
    fd.append('quality', quality);
    fd.append('playlist', isPlaylist ? 'true' : 'false');
    fd.append('subtitles', subtitles ? 'true' : 'false');
    fd.append('sub_langs', subLangs);
    fd.append('auto_subs', autoSubs ? 'true' : 'false');
    fd.append('metadata', metadata ? 'true' : 'false');
    fd.append('thumbnail', thumbnail ? 'true' : 'false');
    fd.append('audio_lang', audioLang);
    // Formato de saída — só o relevante para o tipo escolhido; o outro segue
    // em 'auto' e o backend ignora.
    fd.append('container',
      mediaType === 'video' ? (document.getElementById('adv-container')?.value || 'auto') : 'auto');
    fd.append('audio_format',
      mediaType === 'audio' ? (document.getElementById('adv-audio-format')?.value || 'auto') : 'auto');
    const res = await fetch('/api/download-advanced', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { showToast(data.detail || 'Erro ao iniciar download.', 'error'); return; }
    // Uma mensagem só: o aviso de corte ia num toast que a navegação logo abaixo apagava
    // (revisão, volta 9), e quem tem o Repositório de Mídia nunca o via.
    const msgInicio = data.total > 1
      ? `${data.submitted}/${data.total} downloads iniciados${data.truncated ? ' (limite atingido — o restante ficou de fora)' : ''}.`
      : 'Download iniciado.';
    const tipoInicio = data.truncated ? '' : 'success';
    if (isBatch) {
      document.getElementById('adv-urls-batch').value = '';
      _updateAdvBatchCount();
    } else {
      document.getElementById('adv-url-input').value = '';
    }
    // Downloads aparecem (com progresso ao vivo) na Biblioteca de Mídia —
    // o polling da biblioteca (_ensureMediaProgressPolling) cuida do resto.
    // O POST já respondeu; a mensagem (com o aviso de corte) vai junto para a outra página.
    // Sem o módulo Biblioteca, fica aqui e diz onde o arquivo foi parar
    // (a navegação voltaria 303 para esta mesma tela, em silêncio).
    irParaPaginaComAviso('biblioteca', msgInicio, tipoInicio);
  } catch {
    showToast('Erro de rede ao iniciar download.', 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = origLabel;
  }
}
