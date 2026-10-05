/*
 * carousel-criar.js — tela "Criar" (E3): formulário, gravação de áudio, fotos,
 * progresso por etapas (polling de /api/carousel/job/{id}) e cancelamento.
 *
 * As funções puras (formatação, validação, montagem do FormData, máquina de estados
 * da gravação) ficam em CarCriarPure e são exportadas por module.exports para os testes Node.
 * Texto de usuário só entra por textContent; nada de innerHTML com dado.
 */
(function () {
  'use strict';

  var IDENTITY_KEY = 'car-identity';
  var PHOTO_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'];
  var PHOTO_MAX_BYTES = 25 * 1024 * 1024;
  var POLL_MS = 1000;
  var MSG_SEM_ENTRADA = 'Envie ao menos um: link, vídeo, áudio, texto ou fotos.';
  var MSG_SEM_IA = 'IA não configurada — o carrossel será montado sem IA (modo manual).';
  var MSG_PRIVACIDADE = 'O conteúdo é enviado à Anthropic (e, em fotos por IA, o prompt à Gamma).';
  var LANGS = [
    { value: 'pt', label: 'Português', language: 'pt-BR', whisper: 'pt' },
    { value: 'en', label: 'English', language: 'en', whisper: 'en' },
    { value: 'es', label: 'Español', language: 'es', whisper: 'es' },
    { value: 'auto', label: 'Detectar automaticamente', language: 'pt-BR', whisper: 'auto' }
  ];

  /* ------------------------------------------------------------------ */
  /* Funções puras                                                      */
  /* ------------------------------------------------------------------ */

  /** 75 -> '1:15'; 3725 -> '1:02:05'. */
  function formatClock(sec) {
    var s = Math.max(0, Math.floor(Number(sec) || 0));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    var p = function (n) { return n < 10 ? '0' + n : String(n); };
    return h > 0 ? h + ':' + p(m) + ':' + p(r) : m + ':' + p(r);
  }

  /** 1536 -> '1,5 KB'. */
  function formatSize(bytes) {
    var b = Number(bytes) || 0;
    var un = ['B', 'KB', 'MB', 'GB'];
    var i = 0;
    while (b >= 1024 && i < un.length - 1) { b /= 1024; i++; }
    var txt = i === 0 ? String(Math.round(b)) : (Math.round(b * 10) / 10).toString().replace('.', ',');
    return txt + ' ' + un[i];
  }

  function formatElapsed(sec) { return Math.max(0, Math.floor(Number(sec) || 0)) + 's decorridos'; }

  function hasInput(st) {
    return !!((st.url || '').trim() || (st.text || '').trim() || st.video || st.audio ||
      (st.photos && st.photos.length));
  }

  /** {ok, error?} — precisa de ao menos uma entrada. */
  function validate(st) {
    if (!hasInput(st)) return { ok: false, error: MSG_SEM_ENTRADA };
    return { ok: true };
  }

  /** Confere um arquivo de foto. {ok} ou {ok:false, error}. */
  function validatePhoto(file, currentCount, maxPhotos) {
    var max = maxPhotos || 10;
    if (currentCount >= max) return { ok: false, error: 'No máximo ' + max + ' fotos.' };
    var t = (file && file.type || '').toLowerCase();
    if (PHOTO_TYPES.indexOf(t) === -1) {
      return { ok: false, error: '"' + (file && file.name || 'arquivo') + '" não é PNG, JPEG, WebP ou GIF.' };
    }
    if (file.size > PHOTO_MAX_BYTES) {
      return { ok: false, error: '"' + file.name + '" passa de ' + formatSize(PHOTO_MAX_BYTES) + '.' };
    }
    return { ok: true };
  }

  function langOf(value) {
    for (var i = 0; i < LANGS.length; i++) if (LANGS[i].value === value) return LANGS[i];
    return LANGS[0];
  }

  /** Extensão do arquivo de áudio gravado, conforme o mime do MediaRecorder. */
  function audioFilename(mime) {
    var m = String(mime || '').toLowerCase();
    if (m.indexOf('mp4') !== -1 || m.indexOf('aac') !== -1) return 'audio.m4a';
    if (m.indexOf('ogg') !== -1) return 'audio.ogg';
    return 'audio.webm';
  }

  /**
   * Monta o FormData do POST /api/carousel. Só envia o que tem valor, exceto os campos
   * de configuração (sempre presentes). `Fd` permite injetar outro FormData nos testes.
   */
  function buildFormData(st, Fd) {
    var F = Fd || FormData;
    var fd = new F();
    var url = (st.url || '').trim();
    var text = (st.text || '').trim();
    if (url) fd.append('reel_url', url);
    if (text) fd.append('text', st.text);
    if (st.video) fd.append('video', st.video, st.video.name);
    if (st.audio) fd.append('audio', st.audio, audioFilename(st.audio.type));
    (st.photos || []).forEach(function (p) { fd.append('photos', p.file, p.file.name); });
    if (st.avatar) fd.append('avatar', st.avatar, st.avatar.name);
    if ((st.name || '').trim()) fd.append('name', st.name.trim());
    if ((st.handle || '').trim()) fd.append('handle', st.handle.trim());
    var lg = langOf(st.lang);
    fd.append('style', st.style || 'editorial');
    fd.append('format', st.format || '4:5');
    fd.append('image_source', st.imageSource || 'print');
    fd.append('language', lg.language);
    fd.append('whisper_model', st.whisperModel || 'turbo');
    fd.append('whisper_language', lg.whisper);
    return fd;
  }

  /** Máquina de estados da gravação: idle -> requesting -> recording -> recorded (-> idle). */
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

  /** Estado visual de uma etapa do job (state do servidor -> classe + marca). */
  function stepMark(state, idx) {
    if (state === 'done') return '✓';
    if (state === 'error' || state === 'cancelled') return '!';
    if (state === 'active') return '•';
    return String(idx + 1);
  }

  var pure = {
    formatClock: formatClock, formatSize: formatSize, formatElapsed: formatElapsed,
    hasInput: hasInput, validate: validate, validatePhoto: validatePhoto, buildFormData: buildFormData,
    audioFilename: audioFilename, recNext: recNext, recErrorMessage: recErrorMessage,
    stepMark: stepMark, langOf: langOf, LANGS: LANGS, MSG_SEM_ENTRADA: MSG_SEM_ENTRADA, MSG_SEM_IA: MSG_SEM_IA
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
  function attr(e, o) { Object.keys(o).forEach(function (k) { e.setAttribute(k, o[k]); }); return e; }

  var uid = 0;
  function nextId(p) { uid += 1; return 'car-criar-' + p + '-' + uid; }

  function field(parent, labelText, control, helpText) {
    var wrap = el('div', 'car-field', parent);
    var id = nextId('f');
    control.id = id;
    var lab = el('label', 'car-label', wrap, labelText);
    lab.htmlFor = id;
    wrap.appendChild(control);
    if (helpText) {
      var hid = id + '-help';
      el('p', 'car-help', wrap, helpText).id = hid;
      control.setAttribute('aria-describedby', hid);
    }
    return wrap;
  }

  function loadIdentity() {
    try {
      var o = JSON.parse(localStorage.getItem(IDENTITY_KEY) || 'null');
      if (o && typeof o === 'object') return { name: String(o.name || ''), handle: String(o.handle || '') };
    } catch (e) { /* storage bloqueado */ }
    return { name: '', handle: '' };
  }
  function saveIdentity(st) {
    try { localStorage.setItem(IDENTITY_KEY, JSON.stringify({ name: st.name, handle: st.handle })); } catch (e) { /* ok */ }
  }

  /* ------------------------------------------------------------------ */
  /* Módulo                                                             */
  /* ------------------------------------------------------------------ */

  var S = null;            // estado do formulário (sobrevive à tela de progresso)
  var ctrl = null;         // controlador do mount atual

  function freshState(cfg) {
    var id = loadIdentity();
    var models = (cfg && cfg.whisper_models) || [];
    return {
      url: '', text: '', video: null, audio: null, photos: [], avatar: null,
      name: id.name, handle: id.handle,
      style: 'editorial', imageSource: 'print', format: '4:5',
      whisperModel: models.indexOf('turbo') !== -1 ? 'turbo' : (models[0] || 'turbo'),
      lang: 'pt'
    };
  }

  function mount(root, params, core) {
    return carConfig().then(function (cfg) {
      ctrl = makeController(root, cfg);
      ctrl.showForm();
    }, function (e) {
      var box = el('div', 'car-empty');
      el('p', 'car-error', box, 'Não consegui carregar as opções: ' + (e && e.message ? e.message : 'erro desconhecido'));
      var b = el('button', 'car-btn car-btn-primary', box, 'Tentar de novo');
      b.type = 'button';
      b.addEventListener('click', function () { switchCarouselView('criar', {}); });
      box.querySelector('p').setAttribute('role', 'alert');
      root.replaceChildren(box);
    });
  }

  function unmount() {
    if (ctrl) { ctrl.dispose(); ctrl = null; }
  }

  function canLeave() {
    if (ctrl && ctrl.busy()) {
      return window.confirm('O carrossel ainda está sendo criado. Se você sair, a criação continua no servidor, mas você não verá o resultado aqui. Sair mesmo assim?');
    }
    return true;
  }

  function makeController(root, cfg) {
    if (!S) S = freshState(cfg);
    var objectUrls = [];
    var rec = { state: 'idle', recorder: null, stream: null, chunks: [], t0: 0, timer: null };
    var job = { id: null, timer: null, clock: null, t0: 0, active: false, cancelling: false, failures: 0, token: 0 };
    var disposed = false;
    var refs = {};

    function track(url) { objectUrls.push(url); return url; }
    function freeUrls() { objectUrls.forEach(function (u) { try { URL.revokeObjectURL(u); } catch (e) { /* ok */ } }); objectUrls = []; }

    /* ---------- formulário ---------- */
    function showForm(notice) {
      stopPolling();
      freeUrls();
      refs = {};
      var wrap = el('div', 'car-form-wrap');
      var head = el('header', 'car-header', wrap);
      var ht = el('div', 'car-header-text', head);
      var h = el('h2', 'car-title', ht, 'Novo carrossel');
      h.setAttribute('data-car-focus', '1');
      h.tabIndex = -1;
      el('p', 'car-subtitle', ht, 'Conte uma história por link, vídeo, áudio, fotos ou texto — eu monto os slides.');

      var form = el('form', 'car-form', wrap);
      form.noValidate = true;
      refs.form = form;
      form.addEventListener('submit', function (ev) { ev.preventDefault(); submit(); });

      if (notice) {
        var nb = el('div', 'car-banner ' + (notice.kind === 'error' ? 'is-error' : 'is-info'), form);
        nb.setAttribute('role', notice.kind === 'error' ? 'alert' : 'status');
        el('span', '', nb, notice.text);
      }
      if (!cfg.anthropic) {
        var b1 = el('div', 'car-banner', form);
        b1.setAttribute('role', 'status');
        el('span', '', b1, MSG_SEM_IA);
      } else {
        var b2 = el('div', 'car-banner is-info', form);
        el('span', '', b2, MSG_PRIVACIDADE);
      }

      buildInputs(form);
      buildIdentity(form);
      buildLook(form);

      var act = el('div', 'car-field', form);
      var btn = el('button', 'car-btn car-btn-primary car-btn-block', act, 'Criar meu carrossel');
      btn.type = 'submit';
      refs.submit = btn;

      root.replaceChildren(wrap);
      var t = wrap.querySelector('[data-car-focus]');
      if (notice && t) { try { t.focus(); } catch (e) { /* ok */ } }
    }

    function buildInputs(form) {
      // 3. Link
      var url = el('input', 'car-input', null);
      url.type = 'url'; url.inputMode = 'url'; url.autocomplete = 'off';
      url.placeholder = 'https://www.instagram.com/reel/…';
      url.value = S.url;
      url.addEventListener('input', function () { S.url = url.value; clearError(); });
      field(form, 'Link do Reel ou carrossel (opcional)', url);
      refs.url = url;

      // 4. Botões de áudio e fotos
      var row = el('div', 'car-row', form);
      var recBtn = el('button', 'car-btn car-btn-ghost', row);
      recBtn.type = 'button';
      refs.recBtn = recBtn;
      recBtn.addEventListener('click', onRecClick);
      var photoBtn = el('button', 'car-btn car-btn-ghost', row, 'Escolher até ' + (cfg.max_photos || 10) + ' fotos');
      photoBtn.type = 'button';
      refs.photoBtn = photoBtn;
      var photoIn = el('input', 'car-sr-only', form);
      photoIn.type = 'file'; photoIn.multiple = true; photoIn.accept = PHOTO_TYPES.join(',');
      photoIn.setAttribute('aria-label', 'Escolher fotos');
      photoIn.tabIndex = -1;
      refs.photoIn = photoIn;
      photoBtn.addEventListener('click', function () { photoIn.click(); });
      photoIn.addEventListener('change', function () { addPhotos(photoIn.files); photoIn.value = ''; });

      var recInfo = el('div', 'car-rec', form);
      recInfo.setAttribute('role', 'status');
      refs.recInfo = recInfo;
      var recMsg = el('p', 'car-error car-rec-error', form);
      recMsg.hidden = true;
      refs.recMsg = recMsg;
      var photoMsg = el('p', 'car-error', form);
      photoMsg.hidden = true;
      photoMsg.setAttribute('role', 'alert');
      refs.photoMsg = photoMsg;
      var thumbs = el('ul', 'car-photos', form);
      thumbs.setAttribute('aria-label', 'Fotos escolhidas');
      refs.thumbs = thumbs;
      renderRec();
      renderPhotos();

      // 5. Vídeo
      buildVideo(form);

      // 6. Texto
      var ta = el('textarea', 'car-textarea', null);
      ta.rows = 5;
      ta.placeholder = 'Cole aqui a transcrição, o roteiro ou suas anotações…';
      ta.value = S.text;
      ta.addEventListener('input', function () { S.text = ta.value; clearError(); });
      var tf = field(form, 'Conteúdo falado / anotações', ta);
      refs.text = ta;
      var err = el('p', 'car-field-error', tf);
      err.id = nextId('err');
      err.setAttribute('role', 'alert');
      err.hidden = true;
      refs.err = err;
    }

    function buildVideo(form) {
      var wrap = el('div', 'car-field', form);
      var lid = nextId('vl');
      el('span', 'car-label', wrap, 'Vídeo do Reel').id = lid;
      var inp = el('input', 'car-sr-only', wrap);
      inp.type = 'file'; inp.accept = 'video/*,.mp4,.mov,.m4v,.webm,.mkv';
      inp.tabIndex = -1;
      inp.setAttribute('aria-label', 'Escolher vídeo do Reel');
      refs.videoIn = inp;
      var drop = el('div', 'car-drop', wrap);
      drop.tabIndex = 0;
      drop.setAttribute('role', 'button');
      drop.setAttribute('aria-labelledby', lid);
      refs.drop = drop;
      var info = el('span', '', drop);
      refs.dropInfo = info;
      var rm = el('button', 'car-btn car-btn-ghost', wrap, 'Remover vídeo');
      rm.type = 'button';
      rm.addEventListener('click', function () { S.video = null; renderVideo(); clearError(); });
      refs.videoRm = rm;
      var msg = el('p', 'car-error', wrap);
      msg.hidden = true;
      msg.setAttribute('role', 'alert');
      refs.videoMsg = msg;

      function open() { inp.click(); }
      drop.addEventListener('click', open);
      drop.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); }
      });
      ['dragenter', 'dragover'].forEach(function (n) {
        drop.addEventListener(n, function (ev) { ev.preventDefault(); drop.classList.add('is-over'); });
      });
      ['dragleave', 'drop'].forEach(function (n) {
        drop.addEventListener(n, function (ev) { ev.preventDefault(); drop.classList.remove('is-over'); });
      });
      drop.addEventListener('drop', function (ev) {
        var f = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
        if (f) setVideo(f);
      });
      inp.addEventListener('change', function () { if (inp.files[0]) setVideo(inp.files[0]); inp.value = ''; });
      renderVideo();
    }

    function setVideo(f) {
      var okType = /^video\//.test(f.type) || /\.(mp4|mov|m4v|webm|mkv)$/i.test(f.name);
      if (!okType) {
        refs.videoMsg.textContent = '"' + f.name + '" não parece ser um vídeo.';
        refs.videoMsg.hidden = false;
        return;
      }
      refs.videoMsg.hidden = true;
      S.video = f;
      renderVideo();
      clearError();
    }
    function renderVideo() {
      refs.dropInfo.textContent = S.video
        ? S.video.name + ' — ' + formatSize(S.video.size)
        : 'Clique ou arraste o vídeo do Reel até aqui';
      refs.videoRm.hidden = !S.video;
    }

    /* ---------- fotos ---------- */
    function addPhotos(fileList) {
      var errs = [];
      Array.prototype.forEach.call(fileList || [], function (f) {
        var v = validatePhoto(f, S.photos.length, cfg.max_photos);
        if (!v.ok) { errs.push(v.error); return; }
        S.photos.push({ file: f, url: track(URL.createObjectURL(f)) });
      });
      if (S.photos.length && S.imageSource === 'print') {
        S.imageSource = 'manual';
        if (refs.imgSel) refs.imgSel.value = 'manual';
      }
      refs.photoMsg.textContent = errs.join(' ');
      refs.photoMsg.hidden = !errs.length;
      renderPhotos();
      clearError();
    }
    function renderPhotos() {
      refs.thumbs.replaceChildren();
      refs.thumbs.hidden = !S.photos.length;
      S.photos.forEach(function (p, i) {
        if (!p.url) p.url = track(URL.createObjectURL(p.file));
        var li = el('li', 'car-photo', refs.thumbs);
        var img = el('img', '', li);
        img.src = p.url; img.alt = 'Foto ' + (i + 1) + ': ' + p.file.name;
        var b = el('button', 'car-photo-rm', li, '×');
        b.type = 'button';
        b.setAttribute('aria-label', 'Remover foto ' + (i + 1) + ': ' + p.file.name);
        b.addEventListener('click', function () {
          S.photos.splice(i, 1);
          renderPhotos();
          refs.photoBtn.focus();
        });
      });
      refs.photoBtn.disabled = S.photos.length >= (cfg.max_photos || 10);
    }

    /* ---------- gravação ---------- */
    function pickMime() {
      if (typeof MediaRecorder === 'undefined' || !MediaRecorder.isTypeSupported) return '';
      var c = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
      for (var i = 0; i < c.length; i++) if (MediaRecorder.isTypeSupported(c[i])) return c[i];
      return '';
    }
    function setRec(ev) { rec.state = recNext(rec.state, ev); renderRec(); }

    function onRecClick() {
      if (rec.state === 'recording') { stopRec(); return; }
      if (rec.state === 'requesting') return;
      startRec();
    }
    function startRec() {
      refs.recMsg.hidden = true;
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === 'undefined') {
        refs.recMsg.textContent = 'Este navegador não permite gravar áudio. Envie um arquivo de vídeo ou áudio.';
        refs.recMsg.hidden = false;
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
          if (!blob.size) { setRec('error'); showRecError('A gravação ficou vazia. Tente de novo.'); return; }
          S.audio = blob;
          S.audioSecs = Math.round((Date.now() - rec.t0) / 1000);
          setRec('stop');
          clearError();
        };
        r.start(1000);
        rec.t0 = Date.now();
        rec.timer = setInterval(renderRecTime, 500);
        setRec('granted');
        refs.recBtn.focus();
      }).catch(function (e) {
        setRec(e && (e.name === 'NotAllowedError' || e.name === 'SecurityError') ? 'denied' : 'error');
        showRecError(recErrorMessage(e));
      });
    }
    function showRecError(m) { refs.recMsg.textContent = m; refs.recMsg.hidden = false; refs.recMsg.setAttribute('role', 'alert'); }
    function stopRec() {
      try { if (rec.recorder && rec.recorder.state !== 'inactive') rec.recorder.stop(); } catch (e) { /* ok */ }
    }
    function removeAudio() { S.audio = null; S.audioSecs = 0; setRec('remove'); clearError(); refs.recBtn.focus(); }

    function renderRecTime() {
      var t = document.getElementById('car-rec-time');
      if (t) t.textContent = formatClock((Date.now() - rec.t0) / 1000);
    }
    function renderRec() {
      if (!refs.recBtn) return;
      if (rec.state === 'idle' && S.audio) rec.state = 'recorded';
      var st = rec.state;
      var label = st === 'recording' ? 'Parar gravação'
        : st === 'recorded' ? 'Gravar de novo' : 'Gravar áudio da história';
      refs.recBtn.textContent = label;
      refs.recBtn.classList.toggle('is-recording', st === 'recording');
      refs.recBtn.setAttribute('aria-pressed', st === 'recording' ? 'true' : 'false');
      refs.recBtn.disabled = st === 'requesting';
      refs.recInfo.replaceChildren();
      refs.recInfo.hidden = st === 'idle' || st === 'requesting';
      if (st === 'recording') {
        el('span', 'car-rec-dot', refs.recInfo).setAttribute('aria-hidden', 'true');
        el('span', '', refs.recInfo, 'Gravando… ');
        var t = el('strong', '', refs.recInfo, '0:00');
        t.id = 'car-rec-time';
      } else if (st === 'recorded' && S.audio) {
        el('span', '', refs.recInfo, 'Áudio gravado (' + formatClock(S.audioSecs || 0) + ', ' + formatSize(S.audio.size) + ')');
        var au = el('audio', 'car-rec-audio', refs.recInfo);
        au.controls = true;
        if (!S.audioUrl) S.audioUrl = track(URL.createObjectURL(S.audio));
        au.src = S.audioUrl;
        var rm = el('button', 'car-btn car-btn-ghost', refs.recInfo, 'Remover áudio');
        rm.type = 'button';
        rm.addEventListener('click', removeAudio);
      }
    }

    /* ---------- identidade e visual ---------- */
    function buildIdentity(form) {
      var fs = el('fieldset', 'car-fieldset', form);
      el('legend', 'car-label', fs, 'Identidade nos slides');
      var top = el('div', 'car-identity', fs);
      var av = el('button', 'car-avatar', top);
      av.type = 'button';
      av.setAttribute('aria-label', 'Escolher foto de perfil');
      refs.avatarBtn = av;
      var avIn = el('input', 'car-sr-only', top);
      avIn.type = 'file'; avIn.accept = PHOTO_TYPES.join(','); avIn.tabIndex = -1;
      avIn.setAttribute('aria-label', 'Foto de perfil');
      refs.avatarIn = avIn;
      av.addEventListener('click', function () { avIn.click(); });
      avIn.addEventListener('change', function () {
        var f = avIn.files[0]; avIn.value = '';
        if (!f) return;
        var v = validatePhoto(f, 0, 1);
        if (!v.ok) { carToast(v.error, 'error'); return; }
        S.avatar = f; S.avatarUrl = null; renderAvatar();
      });
      var fields = el('div', 'car-identity-fields', top);
      var nm = el('input', 'car-input', null);
      nm.type = 'text'; nm.autocomplete = 'name'; nm.maxLength = 100; nm.value = S.name;
      nm.addEventListener('input', function () { S.name = nm.value; saveIdentity(S); });
      field(fields, 'Nome', nm);
      var hd = el('input', 'car-input', null);
      hd.type = 'text'; hd.autocomplete = 'off'; hd.maxLength = 60; hd.placeholder = '@seuperfil'; hd.value = S.handle;
      hd.addEventListener('input', function () { S.handle = hd.value; saveIdentity(S); });
      field(fields, '@ do Instagram', hd);
      refs.name = nm; refs.handle = hd;
      var rm = el('button', 'car-btn car-btn-ghost', fs, 'Remover foto de perfil');
      rm.type = 'button';
      rm.addEventListener('click', function () { S.avatar = null; S.avatarUrl = null; renderAvatar(); });
      refs.avatarRm = rm;
      renderAvatar();
    }
    function renderAvatar() {
      refs.avatarBtn.replaceChildren();
      if (S.avatar) {
        if (!S.avatarUrl) S.avatarUrl = track(URL.createObjectURL(S.avatar));
        var img = el('img', '', refs.avatarBtn);
        img.src = S.avatarUrl; img.alt = '';
      } else {
        el('span', '', refs.avatarBtn, ((S.name || '?').trim().charAt(0) || '?').toUpperCase()).setAttribute('aria-hidden', 'true');
      }
      refs.avatarRm.hidden = !S.avatar;
    }

    function select(form, label, options, value, onChange) {
      var s = el('select', 'car-select', null);
      options.forEach(function (o) {
        var op = el('option', '', s, o.label);
        op.value = o.value;
      });
      s.value = value;
      s.addEventListener('change', function () { onChange(s.value); });
      return { sel: s, wrap: field(form, label, s) };
    }

    function buildLook(form) {
      // Estilo + mini-preview
      var styles = Object.keys(cfg.styles || {});
      var names = { editorial: 'Editorial', dark: 'Dark', moderno: 'Moderno', minimalista: 'Minimalista', viral: 'Viral', storytelling: 'Storytelling', twitter: 'Twitter' };
      var st = select(form, 'Estilo visual', styles.map(function (k) { return { value: k, label: names[k] || k }; }),
        S.style, function (v) { S.style = v; renderPreview(); });
      refs.styleSel = st.sel;
      var prev = el('div', 'car-style-preview', st.wrap);
      prev.setAttribute('aria-hidden', 'true');
      refs.preview = prev;
      renderPreview();

      var imgOpts = [
        { value: 'print', label: 'Quadros do vídeo' },
        { value: 'none', label: 'Só texto' }
      ];
      if (cfg.gamma) imgOpts.push({ value: 'ai', label: 'Fotos geradas por IA (Gamma)' });
      imgOpts.push({ value: 'manual', label: 'Minhas fotos' });
      if (S.imageSource === 'ai' && !cfg.gamma) S.imageSource = 'print';
      var im = select(form, 'Imagens do carrossel', imgOpts, S.imageSource, function (v) { S.imageSource = v; });
      refs.imgSel = im.sel;

      var fm = Object.keys(cfg.formats || { '4:5': 1 });
      var ff = select(form, 'Formato', fm.map(function (k) {
        return { value: k, label: (cfg.formats[k] && cfg.formats[k].label) || k };
      }), S.format, function (v) { S.format = v; renderPreview(); });
      refs.fmtSel = ff.sel;

      var row = el('div', 'car-row', form);
      var models = (cfg.whisper_models && cfg.whisper_models.length) ? cfg.whisper_models : ['turbo'];
      var wm = select(row, 'Modelo do Whisper', models.map(function (m) { return { value: m, label: m }; }),
        models.indexOf(S.whisperModel) !== -1 ? S.whisperModel : models[0], function (v) { S.whisperModel = v; });
      refs.modelSel = wm.sel;
      S.whisperModel = wm.sel.value;
      var lg = select(row, 'Idioma', LANGS.map(function (l) { return { value: l.value, label: l.label }; }),
        S.lang, function (v) { S.lang = v; });
      refs.langSel = lg.sel;
    }

    function renderPreview() {
      if (!refs.preview) return;
      refs.preview.replaceChildren();
      if (!window.CarouselSlide) return;
      var slide = { kind: 'capa', title: 'Sua história vira carrossel', body: 'Cada ideia em um slide.', highlight: 'carrossel' };
      var fmt = S.format && cfg.formats && cfg.formats[S.format] ? S.format : '4:5';
      try {
        CarouselSlide.mountScaled(refs.preview, slide,
          { style: cfg.styles[S.style], styleName: S.style, format: fmt, index: 0, total: 5 }, 132);
      } catch (e) { console.error('mini-preview', e); }
    }

    /* ---------- validação e envio ---------- */
    function clearError() {
      if (!refs.err) return;
      refs.err.hidden = true;
      [refs.url, refs.text].forEach(function (c) {
        if (!c) return;
        c.removeAttribute('aria-invalid');
        c.removeAttribute('aria-describedby');
      });
    }
    function showError(msg) {
      refs.err.textContent = msg;
      refs.err.hidden = false;
      [refs.url, refs.text].forEach(function (c) {
        c.setAttribute('aria-invalid', 'true');
        c.setAttribute('aria-describedby', refs.err.id);
      });
      refs.text.focus();
    }

    function submit() {
      if (job.active) return;
      var v = validate(S);
      if (!v.ok) { showError(v.error); return; }
      if (rec.state === 'recording') stopRec();
      refs.submit.disabled = true;
      refs.submit.textContent = 'Enviando…';
      var fd = buildFormData(S);
      carApi('', { method: 'POST', form: fd }).then(function (r) {
        if (disposed) return;
        if (!r || !r.job_id) throw new Error('O servidor não devolveu a tarefa.');
        startProgress(r.job_id);
      }).catch(function (e) {
        if (disposed) return;
        refs.submit.disabled = false;
        refs.submit.textContent = 'Criar meu carrossel';
        showFormError(e && e.message ? e.message : 'Não consegui enviar. Tente de novo.');
      });
    }
    function showFormError(msg) {
      var old = refs.form.querySelector('.car-banner.is-error');
      if (old) old.remove();
      var b = el('div', 'car-banner is-error');
      b.setAttribute('role', 'alert');
      el('span', '', b, msg);
      refs.form.insertBefore(b, refs.form.firstChild);
      b.scrollIntoView({ block: 'nearest' });
    }

    /* ---------- progresso ---------- */
    var pv = {};
    function startProgress(jobId) {
      job.id = jobId; job.active = true; job.cancelling = false; job.failures = 0;
      job.t0 = Date.now(); job.token += 1;
      freeUrls(); S.photos.forEach(function (p) { p.url = null; }); S.avatarUrl = null; S.audioUrl = null;
      var wrap = el('div', 'car-progress-view');
      var h = el('h2', 'car-title', wrap, 'Criando seu carrossel…');
      h.tabIndex = -1; h.setAttribute('data-car-focus', '1');
      pv.sub = el('p', 'car-subtitle', wrap, 'Isso leva de alguns segundos a alguns minutos, conforme o vídeo.');
      pv.sub.setAttribute('role', 'status');
      pv.steps = el('ol', 'car-steps', wrap);
      pv.elapsed = el('p', 'car-hint', wrap, formatElapsed(0));
      pv.warn = el('div', 'car-warns', wrap);
      pv.cancel = el('button', 'car-btn car-btn-danger', wrap, 'Cancelar criação');
      pv.cancel.type = 'button';
      pv.cancel.addEventListener('click', cancelJob);
      root.replaceChildren(wrap);
      try { h.focus(); } catch (e) { /* ok */ }
      renderSteps([{ key: 'ler', label: 'Lendo o conteúdo', state: 'active' }]);
      job.clock = setInterval(function () { pv.elapsed.textContent = formatElapsed((Date.now() - job.t0) / 1000); }, 1000);
      schedulePoll(0);
    }

    function renderSteps(steps) {
      pv.steps.replaceChildren();
      steps.forEach(function (s, i) {
        var li = el('li', 'car-step is-' + (s.state === 'cancelled' ? 'error' : s.state), pv.steps);
        if (s.state === 'active') li.setAttribute('aria-current', 'step');
        var m = el('span', 'car-step-mark', li, stepMark(s.state, i));
        m.setAttribute('aria-hidden', 'true');
        var lab = el('span', '', li, s.label);
        var state = { pending: 'pendente', active: 'em andamento', done: 'concluída', error: 'com erro', cancelled: 'cancelada' }[s.state] || '';
        el('span', 'car-sr-only', li, ' — ' + state);
        if (s.state === 'active') li.appendChild(el('span', 'car-spinner', null)).setAttribute('aria-hidden', 'true');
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
        onJob(j);
      }).catch(function (e) {
        if (disposed || token !== job.token) return;
        job.failures += 1;
        if ((e && e.status === 404) || job.failures >= 5) {
          failJob((e && e.status === 404) ? 'A tarefa não foi encontrada (o servidor pode ter reiniciado).' : (e && e.message) || 'Perdi a conexão com o servidor.');
        } else schedulePoll(POLL_MS);
      });
    }

    function onJob(j) {
      if (Array.isArray(j.steps) && j.steps.length) renderSteps(j.steps);
      if (j.sub && j.sub.label) {
        pv.sub.textContent = j.sub.label + (typeof j.sub.pct === 'number' ? ' (' + Math.round(j.sub.pct) + '%)' : '');
      }
      pv.warn.replaceChildren();
      (j.warnings || []).forEach(function (w) {
        var b = el('div', 'car-banner', pv.warn);
        el('span', '', b, w);
      });
      if (j.status === 'running') { schedulePoll(POLL_MS); return; }
      stopPolling();
      job.active = false;
      if (j.status === 'done') {
        var cid = j.carousel_id;
        if (!cid) { failJob('A criação terminou, mas não recebi o carrossel. Veja "Meus carrosséis".'); return; }
        (j.warnings || []).slice(0, 3).forEach(function (w) { carToast(w, 'warn'); });
        S = null;   // formulário zerado na próxima vez
        switchCarouselView('editor', { id: cid });
        return;
      }
      if (j.status === 'cancelled') {
        showForm({ kind: 'info', text: 'Criação cancelada. Seus dados continuam aqui.' });
        return;
      }
      failJob(j.error || 'Não foi possível criar o carrossel.', j.steps);
    }

    function failJob(msg, steps) {
      stopPolling();
      job.active = false;
      var wrap = el('div', 'car-progress-view');
      var h = el('h2', 'car-title', wrap, 'Não consegui criar o carrossel');
      h.tabIndex = -1; h.setAttribute('data-car-focus', '1');
      var b = el('div', 'car-banner is-error', wrap);
      b.setAttribute('role', 'alert');
      el('span', '', b, msg);
      if (steps && steps.length) {
        pv = { steps: el('ol', 'car-steps', wrap) };
        renderSteps(steps);
      }
      var back = el('button', 'car-btn car-btn-primary', wrap, 'Voltar e tentar de novo');
      back.type = 'button';
      back.addEventListener('click', function () { showForm(); });
      root.replaceChildren(wrap);
      try { h.focus(); } catch (e) { /* ok */ }
    }

    function cancelJob() {
      if (job.cancelling || !job.id) return;
      job.cancelling = true;
      pv.cancel.disabled = true;
      pv.cancel.textContent = 'Cancelando…';
      carApi('/job/' + encodeURIComponent(job.id) + '/cancel', { method: 'POST' }).catch(function (e) {
        job.cancelling = false;
        pv.cancel.disabled = false;
        pv.cancel.textContent = 'Cancelar criação';
        carToast(e && e.message ? e.message : 'Não consegui cancelar.', 'error');
      });
    }

    function stopPolling() {
      clearTimeout(job.timer); job.timer = null;
      clearInterval(job.clock); job.clock = null;
      job.token += 1;
    }

    function dispose() {
      disposed = true;
      stopPolling();
      clearInterval(rec.timer);
      try { if (rec.recorder && rec.recorder.state !== 'inactive') rec.recorder.stop(); } catch (e) { /* ok */ }
      if (rec.stream) rec.stream.getTracks().forEach(function (t) { t.stop(); });
      freeUrls();
      if (S) { S.audioUrl = null; S.avatarUrl = null; S.photos.forEach(function (p) { p.url = null; }); }
    }

    return {
      showForm: showForm, dispose: dispose,
      busy: function () { return job.active; }
    };
  }

  if (typeof CarCore !== 'undefined') {
    CarCore.register('criar', { mount: mount, unmount: unmount, canLeave: canLeave });
  }
})();
