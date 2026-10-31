/*
 * carousel-criar.js — tela "Novo carrossel" (bloco D, handoff §4.2).
 *
 * Duas colunas: formulário em 3 seções (De onde vem a história? · Como deve ficar? ·
 * Quem assina) + prévia fixa de 300 px (some abaixo de 1100 px). Rodapé com o aviso de
 * privacidade (nome real do provedor, de ai_status) e "Criar carrossel". Ao criar, modal
 * "Montando seu carrossel…" em 4 passos acompanhando /api/carousel/job/{id}, com cancelar.
 *
 * Funções puras exportadas por module.exports para os testes Node.
 * Texto de usuário só entra por textContent / value; nada de innerHTML com dado.
 */
(function () {
  'use strict';

  var PHOTO_TYPES = ['image/png', 'image/jpeg', 'image/webp'];
  var PHOTO_EXT = /\.(png|jpe?g|webp)$/i;
  var VIDEO_TYPES = ['video/mp4', 'video/quicktime', 'video/webm'];
  var VIDEO_EXT = /\.(mp4|mov|webm)$/i;
  var PHOTO_MAX_BYTES = 25 * 1024 * 1024;
  var MAX_PHOTOS = 10;
  var POLL_MS = 1000;
  var LINK_RE = /^https?:\/\/\S+$/i;

  var SOURCES = [
    { key: 'link',   label: 'Link',  sub: 'Reel ou post' },
    { key: 'video',  label: 'Vídeo', sub: 'Arquivo do Reel' },
    { key: 'audio',  label: 'Áudio', sub: 'Gravar agora' },
    { key: 'text',   label: 'Texto', sub: 'Roteiro ou notas' },
    { key: 'photos', label: 'Fotos', sub: 'Até 10' }
  ];
  var IMAGES = [
    { key: 'print',  label: 'Quadros do vídeo' },
    { key: 'ai',     label: 'Fotos por IA' },
    { key: 'manual', label: 'Minhas fotos' },
    { key: 'none',   label: 'Só texto' }
  ];
  var FORMATS = [
    { key: '4:5',  label: 'Feed',     sub: '1080 × 1350', iw: 16, ih: 20, ratio: 1.25 },
    { key: '1:1',  label: 'Quadrado', sub: '1080 × 1080', iw: 18, ih: 18, ratio: 1 },
    { key: '9:16', label: 'Stories',  sub: '1080 × 1920', iw: 13, ih: 23, ratio: 16 / 9 }
  ];
  var FORMAT_NAMES = { '4:5': 'Feed 4:5', '1:1': 'Quadrado 1:1', '9:16': 'Stories 9:16' };
  var STYLE_ORDER = ['editorial', 'dark', 'moderno', 'minimalista', 'viral', 'storytelling', 'twitter'];
  var STYLE_NAMES = { editorial: 'Editorial', dark: 'Dark', moderno: 'Moderno', minimalista: 'Minimalista',
                      viral: 'Viral', storytelling: 'Story', twitter: 'Twitter / X' };
  var WHISPER = [
    { value: 'turbo', label: 'turbo (recomendado)' },
    { value: 'mlx-turbo', label: 'turbo MLX (~3× mais rápido no Mac)' },
    { value: 'large-v3', label: 'large-v3 (mais preciso)' },
    { value: 'medium', label: 'medium' },
    { value: 'small', label: 'small' },
    { value: 'base', label: 'base (mais rápido)' }
  ];
  var LANGS = [
    { value: 'pt', label: 'Português', short: 'Português' },
    { value: 'en', label: 'English', short: 'English' },
    { value: 'es', label: 'Español', short: 'Español' },
    { value: 'auto', label: 'Detectar automaticamente', short: 'Detectar' }
  ];
  // Etapas do servidor → 4 passos do modal (handoff §4.2).
  var STEP_GROUPS = [
    { label: 'Lendo o conteúdo', keys: ['ler', 'preparar'] },
    { label: 'Escrevendo os slides', keys: ['roteiro'] },
    { label: 'Montando as imagens', keys: ['salvar'] },
    { label: 'Revisando o texto', keys: ['abrir'] }
  ];
  var SAMPLE = { kind: 'capa', title: 'Sua história vira carrossel', highlight: 'carrossel', body: 'Cada ideia em um slide.' };

  var MSG = {
    link: 'Cole um link do Instagram ou escolha outra fonte.',
    video: 'Escolha o vídeo do Reel (MP4, MOV ou WEBM).',
    audio: 'Grave o áudio da história antes de criar.',
    text: 'Escreva pelo menos uma frase.',
    photos: 'Escolha pelo menos uma foto.'
  };

  /* ------------------------------------------------------------------ */
  /* Funções puras                                                      */
  /* ------------------------------------------------------------------ */

  function _p2(n) { return n < 10 ? '0' + n : String(n); }

  /** Cronômetro: 75 → '01:15'; 3725 → '1:02:05'. */
  function formatClock(sec) {
    var s = Math.max(0, Math.floor(Number(sec) || 0));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    return h > 0 ? h + ':' + _p2(m) + ':' + _p2(r) : _p2(m) + ':' + _p2(r);
  }

  /** 1536 → '1,5 KB'. */
  function formatSize(bytes) {
    var b = Number(bytes) || 0;
    var un = ['B', 'KB', 'MB', 'GB'];
    var i = 0;
    while (b >= 1024 && i < un.length - 1) { b /= 1024; i++; }
    var txt = i === 0 ? String(Math.round(b)) : (Math.round(b * 10) / 10).toString().replace('.', ',');
    return txt + ' ' + un[i];
  }

  /** Valida a fonte escolhida. {ok:true} ou {ok:false, field, error}. */
  function validate(st) {
    var src = st && st.source;
    if (src === 'link') {
      return LINK_RE.test(String(st.url || '').trim()) ? { ok: true } : { ok: false, field: 'link', error: MSG.link };
    }
    if (src === 'video') return st.video ? { ok: true } : { ok: false, field: 'video', error: MSG.video };
    if (src === 'audio') return st.audio ? { ok: true } : { ok: false, field: 'audio', error: MSG.audio };
    if (src === 'text') return String(st.text || '').trim() ? { ok: true } : { ok: false, field: 'text', error: MSG.text };
    if (src === 'photos') return (st.photos && st.photos.length) ? { ok: true } : { ok: false, field: 'photos', error: MSG.photos };
    return { ok: false, field: 'source', error: 'Escolha de onde vem a história.' };
  }

  /** Confere uma foto. {ok} ou {ok:false, error}. */
  function validatePhoto(file, currentCount, maxPhotos) {
    var max = maxPhotos || MAX_PHOTOS;
    if (currentCount >= max) return { ok: false, error: 'No máximo ' + max + ' fotos.' };
    var t = String(file && file.type || '').toLowerCase();
    var n = String(file && file.name || 'arquivo');
    if (PHOTO_TYPES.indexOf(t) === -1 && !(t === '' && PHOTO_EXT.test(n))) {
      return { ok: false, error: '"' + n + '" não é PNG, JPG ou WEBP.' };
    }
    if (file.size > PHOTO_MAX_BYTES) return { ok: false, error: '"' + n + '" passa de ' + formatSize(PHOTO_MAX_BYTES) + '.' };
    return { ok: true };
  }

  /** Vídeo aceito: MP4, MOV ou WEBM (pelo tipo ou pela extensão). */
  function validateVideo(file) {
    var t = String(file && file.type || '').toLowerCase();
    var n = String(file && file.name || 'arquivo');
    if (VIDEO_TYPES.indexOf(t) !== -1 || VIDEO_EXT.test(n)) return { ok: true };
    return { ok: false, error: '"' + n + '" não é MP4, MOV ou WEBM.' };
  }

  /** Extensão do áudio gravado, conforme o mime do MediaRecorder. */
  function audioFilename(mime) {
    var m = String(mime || '').toLowerCase();
    if (m.indexOf('mp4') !== -1 || m.indexOf('aac') !== -1) return 'audio.m4a';
    if (m.indexOf('ogg') !== -1) return 'audio.ogg';
    return 'audio.webm';
  }

  function langOf(value) {
    for (var i = 0; i < LANGS.length; i++) if (LANGS[i].value === value) return LANGS[i];
    return LANGS[0];
  }

  /** IA ok? Sem `ai_status` (servidor antigo) = considera ok. */
  function aiOk(cfg, key) {
    var st = cfg && cfg.ai_status && cfg.ai_status[key];
    if (!st || typeof st !== 'object' || st.ok === undefined) return true;
    return !!st.ok;
  }

  /** Nome do provedor para o aviso de privacidade. */
  function providerLabel(cfg, key) {
    var st = cfg && cfg.ai_status && cfg.ai_status[key];
    var l = st && (st.provider_label || st.provider);
    if (l) return String(l);
    return key === 'image' ? 'IA de imagens configurada' : 'IA de texto configurada';
  }

  /** "O conteúdo é enviado à X para escrever os slides[ e a descrição das fotos à Y]." */
  function privacyText(cfg, imageSource) {
    var t = 'O conteúdo é enviado à ' + providerLabel(cfg, 'text') + ' para escrever os slides';
    if (imageSource === 'ai') t += ' e a descrição das fotos à ' + providerLabel(cfg, 'image');
    return t + '.';
  }

  /** Opção de imagem disponível? Quadros só com link/vídeo; IA só com a IA de imagens ativa. */
  function imageAllowed(key, source, aiImageOk) {
    if (key === 'print') return source === 'link' || source === 'video';
    if (key === 'ai') return aiImageOk !== false;
    return true;
  }

  /** Motivo de uma opção de imagem indisponível (title + texto de ajuda). */
  function imageDisabledReason(key, isAdmin) {
    if (key === 'print') return 'Disponível quando a fonte é link ou vídeo';
    if (key === 'ai') {
      return isAdmin ? 'A IA de imagens não está configurada. Configure em Configurar IA.'
                     : 'A geração de imagens ainda não foi ativada pelo administrador.';
    }
    return '';
  }

  /** Imagem padrão ao trocar de fonte (protótipo): fotos→Minhas fotos; link/vídeo→Quadros; resto mantém. */
  function imageForSource(source, current, aiImageOk) {
    if (source === 'photos') return 'manual';
    if (source === 'link' || source === 'video') return 'print';
    if (current === 'print') return aiImageOk === false ? 'none' : 'ai';
    if (current === 'ai' && aiImageOk === false) return 'none';
    return current || 'none';
  }

  /**
   * FormData do POST /api/carousel. Envia só o campo da fonte escolhida + configuração.
   * `Fd` permite injetar outro FormData nos testes.
   */
  function buildFormData(st, Fd) {
    var F = Fd || FormData;
    var fd = new F();
    var src = st.source || 'link';
    fd.append('source_type', src);
    if (src === 'link') fd.append('reel_url', String(st.url || '').trim());
    if (src === 'video' && st.video) fd.append('video', st.video, st.video.name);
    if (src === 'audio' && st.audio) fd.append('audio', st.audio, audioFilename(st.audio.type));
    if (src === 'text') fd.append('text', st.text);
    if (src === 'photos') (st.photos || []).forEach(function (p) { fd.append('photos', p.file, p.file.name); });
    var notes = String(st.notes || '').trim();
    if (src !== 'text' && notes) fd.append('notes', notes);
    fd.append('style', st.style || 'editorial');
    fd.append('format', st.format || '4:5');
    fd.append('image_source', st.imageSource || 'none');
    if (st.identityId) fd.append('identity_id', st.identityId);
    fd.append('whisper_model', st.whisperModel || 'turbo');
    fd.append('whisper_language', langOf(st.lang).value);
    fd.append('language', 'pt-BR');
    return fd;
  }

  /** Máquina de estados da gravação: idle → requesting → recording → recorded (→ idle). */
  function recNext(state, event) {
    var T = {
      idle:       { start: 'requesting' },
      requesting: { granted: 'recording', denied: 'idle', error: 'idle' },
      recording:  { stop: 'recorded', error: 'idle' },
      recorded:   { start: 'requesting', remove: 'idle' }
    };
    return (T[state] && T[state][event]) || state;
  }

  function recErrorMessage(err) {
    var n = err && err.name;
    if (n === 'NotAllowedError' || n === 'SecurityError') {
      return 'Permissão do microfone negada. Libere o microfone nas configurações do navegador e tente de novo.';
    }
    if (n === 'NotFoundError' || n === 'OverconstrainedError') return 'Não encontrei nenhum microfone neste aparelho.';
    if (n === 'NotReadableError') return 'O microfone está sendo usado por outro aplicativo.';
    return 'Não consegui gravar o áudio: ' + ((err && err.message) || 'erro desconhecido') + '.';
  }

  /** Textos do gravador (protótipo). */
  function recTexts(state, secs) {
    var t = formatClock(secs);
    if (state === 'recording') return { title: 'Gravando… ' + t, sub: 'Toque no quadrado para parar', aria: 'Parar gravação' };
    if (state === 'requesting') return { title: 'Pedindo acesso ao microfone…', sub: 'Permita o microfone no aviso do navegador', aria: 'Aguardando o microfone' };
    if (state === 'recorded') return { title: 'Áudio gravado · ' + t, sub: 'Toque para gravar de novo', aria: 'Gravar de novo' };
    return { title: 'Gravar áudio da história', sub: 'Fale como se contasse para um amigo. 1–3 minutos bastam.', aria: 'Começar a gravar' };
  }

  /**
   * Etapas do servidor → 4 passos do modal: [{label, state: pending|active|done|error}].
   * jobStatus 'done' marca tudo como concluído.
   */
  function mapSteps(steps, jobStatus) {
    var by = {};
    (Array.isArray(steps) ? steps : []).forEach(function (s) { if (s && s.key) by[s.key] = s.state; });
    var out = STEP_GROUPS.map(function (g) {
      var sts = g.keys.map(function (k) { return by[k] || 'pending'; });
      var state;
      if (jobStatus === 'done') state = 'done';
      else if (sts.some(function (x) { return x === 'error' || x === 'cancelled'; })) state = 'error';
      else if (sts.every(function (x) { return x === 'done' || x === 'skipped'; })) state = 'done';
      else if (sts.some(function (x) { return x === 'active' || x === 'done'; })) state = 'active';
      else state = 'pending';
      return { label: g.label, state: state };
    });
    // Nenhum ativo ainda e nada com erro: o primeiro passo pendente vira o atual.
    if (jobStatus === 'running' && !out.some(function (s) { return s.state === 'active' || s.state === 'error'; })) {
      for (var i = 0; i < out.length; i++) if (out[i].state === 'pending') { out[i].state = 'active'; break; }
    }
    return out;
  }

  /** Resumo do "Transcrição (avançado)": 'turbo · Português'. */
  function advSummary(model, lang) { return (model || 'turbo') + ' · ' + langOf(lang).short; }

  /** Modelos do Whisper oferecidos: os do protótipo que o servidor aceita (ou todos do protótipo). */
  function whisperOptions(available) {
    var av = Array.isArray(available) ? available : [];
    var list = WHISPER.filter(function (w) { return !av.length || av.indexOf(w.value) !== -1; });
    return list.length ? list : WHISPER.slice();
  }

  var pure = {
    formatClock: formatClock, formatSize: formatSize, validate: validate, validatePhoto: validatePhoto,
    validateVideo: validateVideo, audioFilename: audioFilename, langOf: langOf, aiOk: aiOk,
    providerLabel: providerLabel, privacyText: privacyText, imageAllowed: imageAllowed,
    imageDisabledReason: imageDisabledReason, imageForSource: imageForSource, buildFormData: buildFormData,
    recNext: recNext, recErrorMessage: recErrorMessage, recTexts: recTexts, mapSteps: mapSteps,
    advSummary: advSummary, whisperOptions: whisperOptions,
    SOURCES: SOURCES, IMAGES: IMAGES, FORMATS: FORMATS, LANGS: LANGS, STEP_GROUPS: STEP_GROUPS, MSG: MSG,
    POLL_MS: POLL_MS
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = pure;
  if (typeof window === 'undefined') return;
  window.CarCriarPure = pure;

  /* ------------------------------------------------------------------ */
  /* DOM                                                                */
  /* ------------------------------------------------------------------ */

  function el(tag, cls, parent, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }
  function btn(cls, parent, text) { var b = el('button', cls, parent, text); b.type = 'button'; return b; }
  var uid = 0;
  function nextId(p) { uid += 1; return 'cvc-' + p + '-' + uid; }
  function slideLib() { return window.CarouselSlide || window.CarSlide || null; }

  /**
   * Grupo de opções com role=radio: um Tab entra, setas mudam (roving tabindex).
   * opts: [{key, disabled, title, build(btnEl)}]; onPick(key).
   */
  function radioGroup(parent, cls, label, opts, current, onPick) {
    var g = el('div', cls, parent);
    g.setAttribute('role', 'radiogroup');
    g.setAttribute('aria-label', label);
    var buttons = [];
    opts.forEach(function (o) {
      var b = btn('', g);
      b.setAttribute('role', 'radio');
      b.setAttribute('data-key', o.key);
      if (o.disabled) { b.disabled = true; b.setAttribute('aria-disabled', 'true'); }
      if (o.title) b.title = o.title;
      o.build(b);
      b.addEventListener('click', function () { if (!b.disabled) onPick(o.key); });
      buttons.push(b);
    });
    function sync(cur) {
      var any = false;
      buttons.forEach(function (b) {
        var on = b.getAttribute('data-key') === cur;
        b.setAttribute('aria-checked', on ? 'true' : 'false');
        b.tabIndex = on ? 0 : -1;
        if (on) any = true;
      });
      if (!any) { var f = buttons.find(function (b) { return !b.disabled; }); if (f) f.tabIndex = 0; }
    }
    g.addEventListener('keydown', function (e) {
      var keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
      if (!(e.key in keys) && e.key !== 'Home' && e.key !== 'End') return;
      var en = buttons.filter(function (b) { return !b.disabled; });
      if (!en.length) return;
      e.preventDefault();
      var i = en.indexOf(document.activeElement);
      var n = e.key === 'Home' ? 0 : e.key === 'End' ? en.length - 1 : (i + keys[e.key] + en.length) % en.length;
      en[n].focus();
      onPick(en[n].getAttribute('data-key'));
    });
    sync(current);
    return { el: g, sync: sync, buttons: buttons };
  }

  /* ------------------------------------------------------------------ */
  /* Módulo                                                             */
  /* ------------------------------------------------------------------ */

  var S = null;            // estado do formulário (sobrevive a voltar à tela)
  var ctrl = null;         // controlador do mount atual

  function freshState(cfg) {
    var models = whisperOptions(cfg && cfg.whisper_models);
    return {
      source: 'link', url: '', text: '', notes: '', video: null, audio: null, audioSecs: 0, photos: [],
      style: 'editorial', format: '4:5', imageSource: 'print', identityId: null,
      whisperModel: models[0].value, lang: 'pt'
    };
  }

  function mount(root) {
    return carConfig().then(function (cfg) {
      ctrl = makeController(root, cfg);
      ctrl.render();
    }, function (e) {
      var page = el('div', 'cv-page');
      var box = el('div', 'cv-error-box', page);
      box.setAttribute('role', 'alert');
      el('span', '', box, 'Não consegui carregar as opções: ' + (e && e.message ? e.message : 'erro desconhecido'));
      var b = btn('cv-btn cv-btn--sm', box, 'Tentar de novo');
      b.addEventListener('click', function () { switchCarouselView('criar', {}); });
      root.replaceChildren(page);
    });
  }

  function unmount() {
    if (ctrl) { ctrl.dispose(); ctrl = null; }
  }

  function canLeave() {
    if (ctrl && ctrl.busy()) {
      return carConfirm({
        title: 'Sair enquanto cria?',
        message: 'O carrossel continua sendo criado no servidor e aparece em Meus carrosséis quando ficar pronto.',
        confirmLabel: 'Sair mesmo assim', cancelLabel: 'Ficar aqui'
      });
    }
    return true;
  }

  function makeController(root, cfg) {
    if (!S) S = freshState(cfg);
    var role = (cfg && cfg.role) || CarCore.role;
    var isAdmin = role === 'admin';
    var aiImage = aiOk(cfg, 'image');
    if (S.imageSource === 'ai' && !aiImage) S.imageSource = imageForSource(S.source, 'ai', false);
    var objectUrls = [];
    var rec = { state: S.audio ? 'recorded' : 'idle', recorder: null, stream: null, chunks: [], t0: 0, timer: null };
    var job = { id: null, timer: null, active: false, cancelling: false, failures: 0, token: 0, modal: null, bg: false };
    var disposed = false;
    var refs = {};
    var ids = { items: null, error: null };
    var mq = window.matchMedia ? window.matchMedia('(max-width: 1099px)') : null;

    function track(url) { objectUrls.push(url); return url; }
    function freeUrls() { objectUrls.forEach(function (u) { try { URL.revokeObjectURL(u); } catch (e) { /* ok */ } }); objectUrls = []; }

    /* ---------- página ---------- */
    function render() {
      freeUrls();
      S.photos.forEach(function (p) { p.url = null; });
      S.audioUrl = null;
      refs = {};
      var page = el('div', 'cvc');
      var main = el('div', 'cvc-main', page);
      var aside = el('aside', 'cvc-aside', page);
      aside.setAttribute('aria-label', 'Prévia');
      refs.aside = aside;

      var head = el('div', 'cvc-head', main);
      var back = btn('cv-crumb', head);
      back.appendChild(svgChevron());
      back.appendChild(document.createTextNode('Meus carrosséis'));
      back.addEventListener('click', function () { switchCarouselView('lista'); });
      var h = el('h1', 'cv-h1 cvc-h1', head, 'Novo carrossel');
      h.setAttribute('data-car-focus', '1');
      h.tabIndex = -1;
      el('p', 'cvc-sub', head, 'Conte a história de um jeito — a IA escreve e monta os slides.');

      refs.formBanner = el('div', 'cvc-banner-slot', main);
      if (!aiOk(cfg, 'text')) {
        var b = el('div', 'cv-banner', refs.formBanner);
        b.setAttribute('role', 'status');
        el('span', '', b, isAdmin
          ? 'Falta configurar a API de textos. Até lá, a criação fica indisponível.'
          : 'A geração de textos ainda não foi ativada pelo administrador.');
        if (isAdmin) {
          var cb = btn('cvl-banner-btn', b, 'Configurar agora');
          cb.addEventListener('click', function () { location.href = '/admin/ia'; });
        }
      }

      buildSource(main);
      buildLook(main);
      buildSigner(main);

      var foot = el('div', 'cvc-foot', main);
      refs.privacy = el('p', 'cvc-privacy', foot, privacyText(cfg, S.imageSource));
      refs.submit = btn('cv-btn cv-btn--primary cv-btn--lg cvc-submit', foot, 'Criar carrossel');
      refs.submit.addEventListener('click', submit);

      buildPreview(aside);
      root.replaceChildren(page);
      loadIdentities();
    }

    function svgChevron() {
      var ns = 'http://www.w3.org/2000/svg';
      var s = document.createElementNS(ns, 'svg');
      s.setAttribute('width', '16'); s.setAttribute('height', '16'); s.setAttribute('viewBox', '0 0 24 24');
      s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor'); s.setAttribute('stroke-width', '2.2');
      s.setAttribute('stroke-linecap', 'round'); s.setAttribute('stroke-linejoin', 'round'); s.setAttribute('aria-hidden', 'true');
      var p = document.createElementNS(ns, 'path'); p.setAttribute('d', 'M15 18l-6-6 6-6'); s.appendChild(p);
      return s;
    }

    function section(parent, n, title) {
      var s = el('section', 'cvc-card', parent);
      var hid = nextId('h');
      s.setAttribute('aria-labelledby', hid);
      var hd = el('div', 'cvc-card-head', s);
      el('span', 'cvc-num', hd, String(n)).setAttribute('aria-hidden', 'true');
      el('h2', 'cv-h2', hd, title).id = hid;
      return s;
    }

    /* ---------- 1. De onde vem a história? ---------- */
    function buildSource(main) {
      var sec = section(main, 1, 'De onde vem a história?');
      refs.srcGroup = radioGroup(sec, 'cvc-sources', 'Fonte do conteúdo', SOURCES.map(function (o) {
        return { key: o.key, build: function (b) { el('strong', '', b, o.label); el('span', '', b, o.sub); } };
      }), S.source, pickSource);
      refs.srcBody = el('div', 'cvc-src-body', sec);
      var det = el('details', 'cvc-details', sec);
      if (String(S.notes || '').trim()) det.open = true;
      el('summary', '', det, 'Adicionar anotações (opcional)');
      var ta = el('textarea', 'cv-textarea cvc-sunk', det);
      ta.rows = 4; ta.placeholder = 'Pontos que não podem faltar, público, tom…';
      ta.setAttribute('aria-label', 'Anotações'); ta.maxLength = 4000;
      ta.value = S.notes || '';
      ta.addEventListener('input', function () { S.notes = ta.value; });
      refs.notes = det;
      renderSourceBody();
    }

    function pickSource(key) {
      if (key === S.source) return;
      if (rec.state === 'recording') stopRec();
      S.source = key;
      S.imageSource = imageForSource(key, S.imageSource, aiImage);
      refs.srcGroup.sync(key);
      renderSourceBody();
      syncImages();
    }

    function fieldError(parent, id) {
      var p = el('p', 'cv-error-text', parent);
      p.id = id; p.setAttribute('role', 'alert'); p.hidden = true;
      return p;
    }

    function renderSourceBody() {
      var body = refs.srcBody;
      body.replaceChildren();
      refs.err = null; refs.errTarget = null;
      refs.notes.hidden = S.source === 'text';
      var src = S.source;
      if (src === 'link') {
        var f = el('div', 'cv-field', body);
        var id = nextId('link');
        var lb = el('label', 'cv-label', f, 'Link do Reel ou carrossel'); lb.htmlFor = id;
        var inp = el('input', 'cv-input cvc-sunk cvc-tall', f);
        inp.id = id; inp.type = 'url'; inp.inputMode = 'url'; inp.autocomplete = 'off';
        inp.placeholder = 'https://www.instagram.com/reel/…'; inp.value = S.url;
        inp.addEventListener('input', function () { S.url = inp.value; clearError(); });
        refs.err = fieldError(f, id + '-err'); refs.errTarget = inp;
      } else if (src === 'video') {
        buildDrop(body, 'video');
      } else if (src === 'photos') {
        buildDrop(body, 'photos');
      } else if (src === 'audio') {
        buildRecorder(body);
      } else if (src === 'text') {
        var ft = el('div', 'cv-field', body);
        var tid = nextId('text');
        var lt = el('label', 'cv-label', ft, 'Roteiro, transcrição ou anotações'); lt.htmlFor = tid;
        var ta = el('textarea', 'cv-textarea cvc-sunk', ft);
        ta.id = tid; ta.rows = 7; ta.placeholder = 'Cole aqui o texto que vai virar carrossel…'; ta.value = S.text;
        ta.addEventListener('input', function () { S.text = ta.value; clearError(); });
        refs.err = fieldError(ft, tid + '-err'); refs.errTarget = ta;
      }
    }

    /* ---------- vídeo e fotos (área de soltar) ---------- */
    function buildDrop(body, kind) {
      var isVideo = kind === 'video';
      var inp = el('input', 'cv-sr-only', body);
      inp.type = 'file'; inp.tabIndex = -1; inp.setAttribute('aria-hidden', 'true');
      inp.accept = isVideo ? 'video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm' : PHOTO_TYPES.join(',') + ',.png,.jpg,.jpeg,.webp';
      if (!isVideo) inp.multiple = true;
      var drop = btn('cvc-drop', body);
      var did = nextId('drop');
      drop.id = did;
      var title = el('strong', '', drop);
      el('span', 'cvc-drop-sub', drop, isVideo ? 'MP4, MOV ou WEBM · clique ou arraste até aqui'
                                              : 'PNG, JPG ou WEBP · até 10 fotos, uma por slide');
      var msg = fieldError(body, did + '-err');
      refs.err = msg; refs.errTarget = drop;
      var list = null;
      if (!isVideo) { list = el('ul', 'cvc-photos', body); list.setAttribute('aria-label', 'Fotos escolhidas'); }

      function paint() {
        if (isVideo) {
          title.textContent = S.video ? S.video.name + ' · ' + formatSize(S.video.size) + ' — trocar' : 'Escolher vídeo do Reel';
          drop.classList.toggle('has-file', !!S.video);
          return;
        }
        var n = S.photos.length;
        title.textContent = n ? n + (n === 1 ? ' foto escolhida' : ' fotos escolhidas') + (n < MAX_PHOTOS ? ' — adicionar mais' : '') : 'Escolher fotos';
        drop.classList.toggle('has-file', n > 0);
        drop.disabled = n >= MAX_PHOTOS;
        list.replaceChildren();
        list.hidden = !n;
        S.photos.forEach(function (p, i) {
          if (!p.url) p.url = track(URL.createObjectURL(p.file));
          var li = el('li', 'cvc-photo', list);
          var img = el('img', '', li);
          img.src = p.url; img.alt = 'Foto ' + (i + 1) + ': ' + p.file.name;
          var rm = btn('cvc-photo-rm', li, '×');
          rm.setAttribute('aria-label', 'Remover foto ' + (i + 1) + ': ' + p.file.name);
          rm.addEventListener('click', function () {
            S.photos.splice(i, 1);
            paint();
            var next = list.querySelectorAll('.cvc-photo-rm')[Math.min(i, S.photos.length - 1)];
            (next || drop).focus();
          });
        });
      }
      function take(files) {
        var errs = [];
        if (isVideo) {
          var f = files && files[0];
          if (!f) return;
          var v = validateVideo(f);
          if (!v.ok) errs.push(v.error); else S.video = f;
        } else {
          Array.prototype.forEach.call(files || [], function (f) {
            var r = validatePhoto(f, S.photos.length, cfg.max_photos || MAX_PHOTOS);
            if (!r.ok) { if (errs.indexOf(r.error) === -1) errs.push(r.error); return; }
            S.photos.push({ file: f, url: null });
          });
        }
        paint();
        if (errs.length) showError(errs.join(' '), false); else clearError();
      }
      drop.addEventListener('click', function () { inp.click(); });
      inp.addEventListener('change', function () { take(inp.files); inp.value = ''; });
      ['dragenter', 'dragover'].forEach(function (n) {
        drop.addEventListener(n, function (ev) { ev.preventDefault(); drop.classList.add('is-over'); });
      });
      ['dragleave', 'drop'].forEach(function (n) {
        drop.addEventListener(n, function (ev) { ev.preventDefault(); drop.classList.remove('is-over'); });
      });
      drop.addEventListener('drop', function (ev) { take(ev.dataTransfer && ev.dataTransfer.files); });
      paint();
    }

    /* ---------- gravação ---------- */
    function buildRecorder(body) {
      var box = el('div', 'cvc-rec', body);
      var b = btn('cvc-rec-btn', box);
      el('span', 'cvc-rec-dot', b).setAttribute('aria-hidden', 'true');
      var txt = el('div', 'cvc-rec-text', box);
      var t = el('strong', '', txt);
      var s = el('span', '', txt);
      t.setAttribute('aria-live', 'off');
      var live = el('span', 'cv-sr-only', box);
      live.setAttribute('role', 'status');
      var player = el('div', 'cvc-rec-player', body);
      var err = fieldError(body, nextId('rec-err'));
      refs.err = err; refs.errTarget = b;
      refs.rec = { btn: b, title: t, sub: s, live: live, player: player };
      b.addEventListener('click', onRecClick);
      paintRec();
    }

    function recSecs() {
      if (rec.state === 'recording') return (Date.now() - rec.t0) / 1000;
      return S.audioSecs || 0;
    }

    function paintRec(announce) {
      var r = refs.rec;
      if (!r || !r.btn.isConnected) return;
      var tx = recTexts(rec.state, recSecs());
      r.title.textContent = tx.title;
      r.sub.textContent = tx.sub;
      r.btn.setAttribute('aria-label', tx.aria);
      r.btn.setAttribute('aria-pressed', rec.state === 'recording' ? 'true' : 'false');
      r.btn.classList.toggle('is-recording', rec.state === 'recording');
      r.btn.disabled = rec.state === 'requesting';
      if (announce) r.live.textContent = announce;
      r.player.replaceChildren();
      if (rec.state === 'recorded' && S.audio) {
        var au = el('audio', '', r.player);
        au.controls = true;
        au.setAttribute('aria-label', 'Ouvir o áudio gravado');
        if (!S.audioUrl) S.audioUrl = track(URL.createObjectURL(S.audio));
        au.src = S.audioUrl;
        var rm = btn('cv-btn cv-btn--sm cv-btn--ghost cv-btn--danger', r.player, 'Remover áudio');
        rm.addEventListener('click', function () {
          S.audio = null; S.audioSecs = 0; S.audioUrl = null;
          rec.state = recNext(rec.state, 'remove'); paintRec('Áudio removido'); r.btn.focus();
        });
      }
    }

    function pickMime() {
      if (typeof MediaRecorder === 'undefined' || !MediaRecorder.isTypeSupported) return '';
      var c = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
      for (var i = 0; i < c.length; i++) if (MediaRecorder.isTypeSupported(c[i])) return c[i];
      return '';
    }
    function setRec(ev, announce) { rec.state = recNext(rec.state, ev); paintRec(announce); }

    function onRecClick() {
      if (rec.state === 'recording') { stopRec(); return; }
      if (rec.state === 'requesting') return;
      startRec();
    }
    function startRec() {
      clearError();
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === 'undefined') {
        showError('Este navegador não permite gravar áudio. Escolha Vídeo ou Texto.', false);
        return;
      }
      setRec('start');
      navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
        if (disposed) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }
        var mime = pickMime();
        var r;
        try { r = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream); }
        catch (e) { stream.getTracks().forEach(function (t) { t.stop(); }); throw e; }
        rec.recorder = r; rec.stream = stream; rec.chunks = [];
        r.ondataavailable = function (ev) { if (ev.data && ev.data.size) rec.chunks.push(ev.data); };
        r.onstop = function () {
          clearInterval(rec.timer);
          if (rec.stream) rec.stream.getTracks().forEach(function (t) { t.stop(); });
          rec.stream = null;
          if (disposed) return;
          var type = (r.mimeType || mime || 'audio/webm').split(';')[0];
          var blob = new Blob(rec.chunks, { type: type });
          if (!blob.size) { setRec('error'); showError('A gravação ficou vazia. Tente de novo.', false); return; }
          S.audio = blob; S.audioUrl = null;
          S.audioSecs = Math.round((Date.now() - rec.t0) / 1000);
          setRec('stop', 'Gravação concluída: ' + formatClock(S.audioSecs));
          clearError();
        };
        r.start(1000);
        rec.t0 = Date.now();
        rec.timer = setInterval(function () { paintRec(); }, 500);
        setRec('granted', 'Gravando');
        if (refs.rec) refs.rec.btn.focus();
      }).catch(function (e) {
        setRec(e && (e.name === 'NotAllowedError' || e.name === 'SecurityError') ? 'denied' : 'error');
        showError(recErrorMessage(e), false);
      });
    }
    function stopRec() {
      try { if (rec.recorder && rec.recorder.state !== 'inactive') rec.recorder.stop(); } catch (e) { /* ok */ }
    }

    /* ---------- 2. Como deve ficar? ---------- */
    function styleKeys() {
      var have = cfg && cfg.styles ? Object.keys(cfg.styles) : STYLE_ORDER;
      var ord = STYLE_ORDER.filter(function (k) { return have.indexOf(k) !== -1; });
      have.forEach(function (k) { if (ord.indexOf(k) === -1) ord.push(k); });
      return ord;
    }
    function styleObj(k) { return (cfg && cfg.styles && cfg.styles[k]) || k; }
    function styleName(k) {
      return (cfg && cfg.labels && cfg.labels.styles && cfg.labels.styles[k]) ||
        (cfg && cfg.styles && cfg.styles[k] && cfg.styles[k].label) || STYLE_NAMES[k] || k;
    }

    function buildLook(main) {
      var sec = section(main, 2, 'Como deve ficar?');
      var f1 = el('div', 'cvc-group', sec);
      var l1 = el('span', 'cvc-group-label', f1, 'Estilo visual');
      l1.id = nextId('lbl');
      var lib = slideLib();
      refs.styleGroup = radioGroup(f1, 'cvc-styles', 'Estilo visual', styleKeys().map(function (k) {
        return {
          key: k, build: function (b) {
            var th = el('span', 'cvc-style-thumb', b);
            th.setAttribute('aria-hidden', 'true');
            if (lib && lib.mountScaled) {
              try {
                lib.mountScaled(th, SAMPLE, { style: styleObj(k), styleName: k, format: '4:5', index: 0, total: 5,
                                              look: { showAuthor: false } }, 80);
              } catch (e) { console.error('miniatura do estilo', k, e); }
            }
            el('span', 'cvc-style-name', b, styleName(k));
          }
        };
      }), S.style, function (k) { S.style = k; refs.styleGroup.sync(k); renderPreview(); });

      var row = el('div', 'cvc-row', sec);
      var f2 = el('div', 'cvc-group', row);
      el('span', 'cvc-group-label', f2, 'Formato');
      refs.fmtGroup = radioGroup(f2, 'cvc-formats', 'Formato', FORMATS.map(function (o) {
        return {
          key: o.key, build: function (b) {
            var box = el('span', 'cvc-fmt-box', b);
            box.setAttribute('aria-hidden', 'true');
            var ic = el('span', 'cvc-fmt-ic', box);
            ic.style.width = o.iw + 'px'; ic.style.height = o.ih + 'px';
            ic.setAttribute('aria-hidden', 'true');
            el('strong', '', b, o.label);
            el('span', '', b, o.sub);
          }
        };
      }), S.format, function (k) { S.format = k; refs.fmtGroup.sync(k); renderPreview(); });

      var f3 = el('div', 'cvc-group', row);
      el('span', 'cvc-group-label', f3, 'Imagens');
      refs.imgWrap = f3;
      refs.imgGroupSlot = el('div', '', f3);
      refs.imgHelp = el('p', 'cv-help cvc-img-help', f3);
      refs.imgHelp.id = nextId('imghelp');
      syncImages();
    }

    function syncImages() {
      if (!refs.imgGroupSlot) return;
      var ae = document.activeElement;
      var hadFocus = ae && refs.imgGroupSlot.contains(ae);
      refs.imgGroupSlot.replaceChildren();
      var help = [];
      refs.imgGroup = radioGroup(refs.imgGroupSlot, 'cvc-images', 'Imagens', IMAGES.map(function (o) {
        var ok = imageAllowed(o.key, S.source, aiImage);
        var why = ok ? '' : imageDisabledReason(o.key, isAdmin);
        if (!ok && o.key === 'ai') help.push(why);
        return { key: o.key, disabled: !ok, title: why, build: function (b) { b.textContent = o.label; } };
      }), S.imageSource, function (k) { S.imageSource = k; refs.imgGroup.sync(k); renderPrivacy(); renderPreview(); });
      refs.imgHelp.textContent = help.join(' ');
      refs.imgHelp.hidden = !help.length;
      if (help.length) refs.imgGroup.el.setAttribute('aria-describedby', refs.imgHelp.id);
      if (hadFocus) {
        var c = refs.imgGroup.el.querySelector('[tabindex="0"]');
        if (c) c.focus();
      }
      renderPrivacy();
      renderPreview();
    }

    function renderPrivacy() { if (refs.privacy) refs.privacy.textContent = privacyText(cfg, S.imageSource); }

    /* ---------- 3. Quem assina ---------- */
    function buildSigner(main) {
      var sec = section(main, 3, 'Quem assina');
      refs.idSlot = el('div', 'cvc-ids-slot', sec);
      var man = btn('cvc-manage', sec, 'Gerenciar identidades');
      man.addEventListener('click', function () {
        if (!window.CarIdentities) return;
        window.CarIdentities.open({
          onChange: function (l) { applyIdentities(l); },
          onClose: function () { if (refs.manage && refs.manage.isConnected) refs.manage.focus(); }
        });
      });
      refs.manage = man;

      var det = el('details', 'cvc-details', sec);
      var sm = el('summary', '', det, 'Transcrição (avançado) · ' + advSummary(S.whisperModel, S.lang));
      var grid = el('div', 'cvc-adv', det);
      function sel(label, options, value, onChange) {
        var f = el('div', 'cv-field', grid);
        var id = nextId('sel');
        var lb = el('label', 'cv-label', f, label); lb.htmlFor = id;
        var s = el('select', 'cv-select cvc-sunk', f);
        s.id = id;
        options.forEach(function (o) { var op = el('option', '', s, o.label); op.value = o.value; });
        s.value = value;
        s.addEventListener('change', function () { onChange(s.value); sm.textContent = 'Transcrição (avançado) · ' + advSummary(S.whisperModel, S.lang); });
        return s;
      }
      var models = whisperOptions(cfg && cfg.whisper_models);
      if (!models.some(function (m) { return m.value === S.whisperModel; })) S.whisperModel = models[0].value;
      sel('Modelo do Whisper', models, S.whisperModel, function (v) { S.whisperModel = v; });
      sel('Idioma do áudio', LANGS, S.lang, function (v) { S.lang = v; });
      paintIdentities();
    }

    function loadIdentities() {
      if (!window.CarIdentities) { ids.error = 'Não consegui carregar as identidades.'; paintIdentities(); return; }
      window.CarIdentities.list().then(applyIdentities).catch(function (e) {
        if (disposed) return;
        ids.error = (e && e.message) || 'Não consegui carregar as identidades.';
        paintIdentities();
      });
    }

    function applyIdentities(list) {
      if (disposed) return;
      ids.items = (list || []).filter(function (i) { return String(i.name || '').trim(); });
      ids.error = null;
      if (!ids.items.some(function (i) { return i.id === S.identityId; })) {
        var d = window.CarIdentities.defaultOf(ids.items);
        S.identityId = d ? d.id : null;
      }
      paintIdentities();
      renderPreview();
    }

    function paintIdentities() {
      var slot = refs.idSlot;
      if (!slot) return;
      slot.replaceChildren();
      if (ids.error) {
        var e = el('p', 'cv-error-text', slot, ids.error);
        e.setAttribute('role', 'alert');
        return;
      }
      if (!ids.items) {
        var sk = el('div', 'cvc-ids');
        sk.setAttribute('aria-hidden', 'true');
        el('div', 'cv-skel cvc-id-skel', sk); el('div', 'cv-skel cvc-id-skel', sk);
        slot.appendChild(sk);
        return;
      }
      var CI = window.CarIdentities;
      refs.idGroup = radioGroup(slot, 'cvc-ids', 'Identidade', ids.items.map(function (i) {
        return {
          key: i.id, build: function (b) {
            el('span', 'cvc-id-av', b, CI.initials(i.name)).setAttribute('aria-hidden', 'true');
            var t = el('span', 'cvc-id-text', b);
            el('strong', '', t, i.name);
            el('span', '', t, CI.handleLabel(i.handle));
            if (i.is_default) el('span', 'cvc-id-badge', b, 'Padrão');
          }
        };
      }), S.identityId, function (k) { S.identityId = k; refs.idGroup.sync(k); renderPreview(); });
    }

    function currentIdentity() {
      return (ids.items || []).find(function (i) { return i.id === S.identityId; }) || null;
    }

    /* ---------- prévia ---------- */
    function buildPreview(aside) {
      el('span', 'cvc-aside-label', aside, 'Prévia');
      refs.stage = el('div', 'cvc-stage', aside);
      refs.stage.setAttribute('aria-hidden', 'true');
      refs.caption = el('span', 'cvc-caption', aside);
      renderPreview();
    }

    function renderPreview() {
      if (!refs.stage) return;
      var fmt = FORMATS.find(function (f) { return f.key === S.format; }) || FORMATS[0];
      refs.caption.textContent = styleName(S.style) + ' · ' + FORMAT_NAMES[fmt.key];
      if (mq && mq.matches) return;     // prévia escondida: não desenha à toa
      var lib = slideLib();
      if (!lib || !lib.mountScaled) return;
      var w = Math.round(Math.min(264, 400 / fmt.ratio));
      var idt = currentIdentity();
      var slide = { kind: SAMPLE.kind, title: SAMPLE.title, highlight: SAMPLE.highlight, body: SAMPLE.body };
      if (S.imageSource === 'none') slide.design = { imageMode: 'none' };
      try {
        lib.mountScaled(refs.stage, slide, {
          style: styleObj(S.style), styleName: S.style, format: fmt.key, index: 0, total: 7,
          look: { showAuthor: true },
          identity: idt ? { name: idt.name, handle: idt.handle, avatar: null } : null
        }, w);
      } catch (e) { console.error('prévia', e); }
    }
    function onMq() { renderPreview(); }

    /* ---------- validação e envio ---------- */
    function clearError() {
      if (refs.err) { refs.err.hidden = true; refs.err.textContent = ''; }
      if (refs.errTarget) { refs.errTarget.removeAttribute('aria-invalid'); refs.errTarget.removeAttribute('aria-describedby'); }
    }
    function showError(msg, focus) {
      if (!refs.err) { carToast(msg, 'error'); return; }
      refs.err.textContent = msg;
      refs.err.hidden = false;
      if (refs.errTarget) {
        refs.errTarget.setAttribute('aria-invalid', 'true');
        refs.errTarget.setAttribute('aria-describedby', refs.err.id);
        if (focus) { try { refs.errTarget.focus(); } catch (e) { /* ok */ } }
      }
    }
    function showFormError(msg) {
      refs.formBanner.querySelectorAll('.cvc-form-error').forEach(function (n) { n.remove(); });
      var b = el('div', 'cv-banner cv-banner--danger cvc-form-error');
      b.setAttribute('role', 'alert');
      el('span', '', b, msg);
      refs.formBanner.insertBefore(b, refs.formBanner.firstChild);
      b.scrollIntoView({ block: 'nearest' });
    }

    function submit() {
      if (job.active) return;
      var v = validate(S);
      if (!v.ok) { showError(v.error, true); return; }
      if (rec.state === 'recording') { stopRec(); return; }
      refs.formBanner.querySelectorAll('.cvc-form-error').forEach(function (n) { n.remove(); });
      refs.submit.disabled = true;
      refs.submit.textContent = 'Enviando…';
      carApi('', { method: 'POST', form: buildFormData(S) }).then(function (r) {
        if (disposed) return;
        if (!r || !r.job_id) throw new Error('O servidor não devolveu a tarefa.');
        startProgress(r.job_id);
      }).catch(function (e) {
        if (disposed) return;
        resetSubmit();
        showFormError(e && e.message ? e.message : 'Não consegui enviar. Tente de novo.');
      });
    }
    function resetSubmit() {
      if (!refs.submit) return;
      refs.submit.disabled = false;
      refs.submit.textContent = 'Criar carrossel';
    }

    /* ---------- progresso (modal) ---------- */
    var pv = {};
    function startProgress(jobId) {
      job.id = jobId; job.active = true; job.cancelling = false; job.failures = 0; job.token += 1; job.bg = false;
      if (refs.submit) refs.submit.textContent = 'Criando…';
      var body = el('div', 'cvc-gen');
      pv.list = el('ol', 'cvc-gen-steps', body);
      pv.sub = el('p', 'cvc-gen-sub', body, 'Leva cerca de um minuto. Pode continuar em outra aba.');
      pv.sub.setAttribute('role', 'status');
      pv.warn = el('div', 'cvc-gen-warn', body);
      var foot = el('div', 'cv-modal-foot', body);
      pv.cancel = btn('cv-btn cv-btn--sm cv-btn--danger', foot, 'Cancelar criação');
      pv.cancel.addEventListener('click', cancelJob);
      job.modal = carModal({
        title: 'Montando seu carrossel…', body: body,
        onClose: function () {
          job.modal = null;
          if (job.active && !disposed) {
            job.bg = true;
            if (refs.submit) refs.submit.textContent = 'Criando…';
            carToast('A criação continua. Avisaremos quando o carrossel ficar pronto.');
          }
        }
      });
      job.modal.root.classList.add('cvc-gen-modal');
      paintSteps(mapSteps([], 'running'));
      schedulePoll(0);
    }

    function paintSteps(steps) {
      if (!pv.list) return;
      pv.list.replaceChildren();
      steps.forEach(function (s) {
        var li = el('li', 'cvc-gen-step is-' + s.state, pv.list);
        if (s.state === 'active') li.setAttribute('aria-current', 'step');
        var m = el('span', 'cvc-gen-mark', li, s.state === 'done' ? '✓' : s.state === 'error' ? '!' : '');
        m.setAttribute('aria-hidden', 'true');
        el('span', '', li, s.label);
        var st = { pending: 'pendente', active: 'em andamento', done: 'concluído', error: 'com erro' }[s.state] || '';
        el('span', 'cv-sr-only', li, ' — ' + st);
      });
    }

    function schedulePoll(ms) {
      clearTimeout(job.timer);
      var token = job.token;
      job.timer = setTimeout(function () { poll(token); }, ms);
    }
    function poll(token) {
      if (disposed || token !== job.token || !job.active) return;
      carApi('/job/' + encodeURIComponent(job.id)).then(function (j) {
        if (disposed || token !== job.token) return;
        job.failures = 0;
        onJob(j || {});
      }).catch(function (e) {
        if (disposed || token !== job.token) return;
        job.failures += 1;
        if ((e && e.status === 404) || job.failures >= 5) {
          failJob((e && e.status === 404) ? 'A tarefa não foi encontrada (o servidor pode ter reiniciado).'
                                          : (e && e.message) || 'Perdi a conexão com o servidor.');
        } else schedulePoll(POLL_MS);
      });
    }

    function closeModal() { if (job.modal) { var m = job.modal; job.modal = null; m.close(); } }

    function onJob(j) {
      paintSteps(mapSteps(j.steps, j.status));
      if (pv.sub && j.sub && j.sub.label) {
        pv.sub.textContent = j.sub.label + (typeof j.sub.pct === 'number' ? ' (' + Math.round(j.sub.pct) + '%)' : '');
      }
      if (j.status === 'running') { schedulePoll(POLL_MS); return; }
      stopPolling();
      job.active = false;
      if (j.status === 'done') {
        var cid = j.carousel_id;
        if (!cid) { failJob('A criação terminou, mas não recebi o carrossel. Veja em Meus carrosséis.'); return; }
        var bg = job.bg;
        closeModal();
        (j.warnings || []).slice(0, 3).forEach(function (w) { carToast(w); });
        S = null;
        if (bg) {
          S = freshState(cfg);       // o formulário continua na tela: começa outro do zero
          render();
          carToast('Carrossel criado. Revise e baixe quando quiser.', '', {
            duration: 8000, action: { label: 'Abrir', onClick: function () { switchCarouselView('editor', { id: cid }); } }
          });
          return;
        }
        switchCarouselView('editor', { id: cid });
        carToast('Carrossel criado. Revise e baixe quando quiser.');
        return;
      }
      closeModal();
      resetSubmit();
      if (j.status === 'cancelled') { carToast('Criação cancelada. Seus dados continuam aqui.'); return; }
      failJob(j.error || 'Não foi possível criar o carrossel.');
    }

    function failJob(msg) {
      stopPolling();
      job.active = false;
      closeModal();
      resetSubmit();
      if (!refs.formBanner || !refs.formBanner.isConnected) { carToast(msg, 'error'); return; }
      showFormError(msg);
    }

    function cancelJob() {
      if (job.cancelling || !job.id) return;
      job.cancelling = true;
      pv.cancel.disabled = true;
      pv.cancel.textContent = 'Cancelando…';
      carApi('/job/' + encodeURIComponent(job.id) + '/cancel', { method: 'POST' }).catch(function (e) {
        job.cancelling = false;
        if (pv.cancel) { pv.cancel.disabled = false; pv.cancel.textContent = 'Cancelar criação'; }
        carToast(e && e.message ? e.message : 'Não consegui cancelar.', 'error');
      });
    }

    function stopPolling() {
      clearTimeout(job.timer); job.timer = null;
      job.token += 1;
    }

    function dispose() {
      disposed = true;
      stopPolling();
      closeModal();
      clearInterval(rec.timer);
      try { if (rec.recorder && rec.recorder.state !== 'inactive') rec.recorder.stop(); } catch (e) { /* ok */ }
      if (rec.stream) rec.stream.getTracks().forEach(function (t) { t.stop(); });
      if (mq) { try { mq.removeEventListener('change', onMq); } catch (e) { /* ok */ } }
      freeUrls();
      if (S) { S.audioUrl = null; S.photos.forEach(function (p) { p.url = null; }); }
    }

    if (mq) { try { mq.addEventListener('change', onMq); } catch (e) { /* Safari antigo */ } }

    return { render: render, dispose: dispose, busy: function () { return job.active; } };
  }

  if (typeof CarCore !== 'undefined') {
    CarCore.register('criar', { mount: mount, unmount: unmount, canLeave: canLeave });
  }
})();
