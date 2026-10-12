/*
 * carousel-identities.js — modal "Identidades" (bloco D, handoff §4.5).
 *
 * Quem assina os slides: nome + @. O carrossel guarda só identity_id, então editar
 * uma identidade muda todos os carrosséis ligados a ela. Usado pela tela Novo
 * carrossel e pelo editor (aba Design):
 *
 *   CarIdentities.list(owner)                 → Promise<[{id,name,handle,is_default,count}]>
 *   CarIdentities.open({owner, onChange})     → abre o modal; onChange(lista) a cada alteração
 *   CarIdentities.create(owner, {name, handle})
 *   CarIdentities.update(owner, id, {name?, handle?, is_default?})
 *   CarIdentities.remove(owner, id, reassignTo) → Promise<{moved}>
 *   CarIdentities.initials(name) · .handleLabel(handle) · .defaultOf(lista)
 *
 * `owner` só é usado pelo admin para gerenciar as da equipe ('public'); vazio = as do papel atual.
 * Funções puras exportadas por module.exports para os testes em Node.
 * SEGURANÇA: nome e @ entram só por textContent / value. Nada de innerHTML.
 */
(function () {
  'use strict';

  var MAX_NAME = 120;
  var MAX_HANDLE = 60;
  var MSG_NOME = 'Dê um nome para a identidade.';
  var MSG_UMA = 'Precisa existir pelo menos uma identidade';

  /* ------------------------------------------------------------------ */
  /* Funções puras                                                      */
  /* ------------------------------------------------------------------ */

  /** 'Ana Silva' → 'AS'; '' → '?'. */
  function initials(name) {
    var parts = String(name == null ? '' : name).trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    return parts.map(function (w) { return w.charAt(0); }).join('').slice(0, 2).toUpperCase();
  }

  /** O que o usuário digita no @: tira o "@" do começo e os espaços. */
  function normalizeHandle(s) {
    return String(s == null ? '' : s).replace(/^@+/, '').replace(/\s+/g, '');
  }

  /** '@anasilva' ou 'sem @'. */
  function handleLabel(handle) {
    var h = String(handle == null ? '' : handle).trim();
    return h ? '@' + h : 'sem @';
  }

  /** Mensagem de erro (PT) ou null. Mesmas regras do servidor. */
  function validateIdentity(v) {
    var name = String(v && v.name != null ? v.name : '').trim();
    var handle = String(v && v.handle != null ? v.handle : '');
    if (!name) return MSG_NOME;
    if (name.length > MAX_NAME) return 'O nome pode ter no máximo ' + MAX_NAME + ' caracteres.';
    if (/\s/.test(handle)) return 'O @ não pode ter espaços.';
    if (handle.indexOf('@') !== -1) return 'Escreva o @ sem o símbolo "@".';
    if (handle.length > MAX_HANDLE) return 'O @ pode ter no máximo ' + MAX_HANDLE + ' caracteres.';
    return null;
  }

  /** '1 carrossel', '3 carrosséis', 'nenhum carrossel'. */
  function usageLabel(n) {
    var c = Number(n) || 0;
    if (!c) return 'nenhum carrossel';
    return c + ' ' + (c === 1 ? 'carrossel' : 'carrosséis');
  }

  /** Identidade padrão da lista (ou a primeira). */
  function defaultOf(list) {
    var l = Array.isArray(list) ? list : [];
    for (var i = 0; i < l.length; i++) if (l[i] && l[i].is_default) return l[i];
    return l[0] || null;
  }

  /** Para onde vão os carrosséis ao excluir `id`: a padrão (se não for ela) ou a primeira outra. */
  function reassignTarget(list, id) {
    var others = (Array.isArray(list) ? list : []).filter(function (x) { return x && x.id !== id; });
    for (var i = 0; i < others.length; i++) if (others[i].is_default) return others[i];
    return others[0] || null;
  }

  /** Texto da confirmação de exclusão (handoff: informa quantos usam e para qual passam). */
  function deleteMessage(count, targetName) {
    var n = Number(count) || 0;
    if (!n) return 'Nenhum carrossel usa esta identidade.';
    return 'Usada em ' + usageLabel(n) + '. ' + (n === 1 ? 'Ele passa' : 'Eles passam') +
      ' a usar “' + (String(targetName || '').trim() || 'Sem nome') + '”.';
  }

  /** Querystring do dono (admin gerenciando as da equipe). */
  function ownerQuery(owner) {
    return owner ? '?owner=' + encodeURIComponent(owner) : '';
  }

  var pure = {
    initials: initials, normalizeHandle: normalizeHandle, handleLabel: handleLabel,
    validateIdentity: validateIdentity, usageLabel: usageLabel, defaultOf: defaultOf,
    reassignTarget: reassignTarget, deleteMessage: deleteMessage, ownerQuery: ownerQuery,
    MAX_NAME: MAX_NAME, MAX_HANDLE: MAX_HANDLE
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = pure;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  /* ------------------------------------------------------------------ */
  /* API                                                                */
  /* ------------------------------------------------------------------ */
  var BASE = '/api/carousel-identities';

  function list(owner) {
    return carApi(BASE + ownerQuery(owner)).then(function (r) { return Array.isArray(r) ? r : []; });
  }
  function create(owner, v) {
    return carApi(BASE + ownerQuery(owner), { method: 'POST', json: { name: String(v.name || '').trim(), handle: normalizeHandle(v.handle) } });
  }
  function update(owner, id, patch) {
    return carApi(BASE + '/' + encodeURIComponent(id) + ownerQuery(owner), { method: 'PATCH', json: patch });
  }
  function remove(owner, id, reassignTo) {
    return carApi(BASE + '/' + encodeURIComponent(id) + ownerQuery(owner), { method: 'DELETE', json: { reassign_to: reassignTo } });
  }

  /* ------------------------------------------------------------------ */
  /* Modal                                                              */
  /* ------------------------------------------------------------------ */
  function el(tag, cls, parent, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }
  function btn(cls, parent, text) {
    var b = el('button', cls, parent, text);
    b.type = 'button';
    return b;
  }
  var uid = 0;

  /**
   * Abre o modal. opts: {owner, onChange(lista), onClose(lista)}.
   * Devolve {close, reload}.
   */
  function open(opts) {
    var o = opts || {};
    var owner = o.owner || '';
    var M = {
      items: null,        // lista do servidor
      editing: null,      // id em edição ('__novo' = rascunho ainda não salvo)
      draft: null,        // {name, handle} da edição aberta
      confirming: null,   // id pedindo confirmação de exclusão
      reassign: null,     // id escolhido para receber os carrosséis
      error: null,        // {id, msg}
      busy: false,
      changed: false
    };

    var body = el('div', 'cvi');
    el('p', 'cvi-intro', body, 'Nome e @ que aparecem nos slides. Ao editar uma identidade, todos os carrosséis vinculados a ela atualizam na hora.');
    var listEl = el('div', 'cvi-list', body);
    listEl.setAttribute('aria-live', 'polite');
    var add = btn('cvi-add', body, '+ Nova identidade');
    el('span', 'cvi-foot', body, 'A identidade padrão já vem marcada ao criar um carrossel novo.');

    var modal = carModal({
      title: 'Identidades', body: body,
      onClose: function () {
        commitOpenEdit(true);
        if (typeof o.onClose === 'function') { try { o.onClose(M.items || []); } catch (e) { console.error(e); } }
      }
    });

    modal.root.classList.add('cvi-modal');

    add.addEventListener('click', function () {
      if (M.busy) return;
      if (!commitOpenEdit(false)) return;
      M.editing = '__novo'; M.draft = { name: '', handle: '' }; M.confirming = null; M.error = null;
      render(true);
    });

    function notify() {
      M.changed = true;
      if (typeof o.onChange === 'function') { try { o.onChange(M.items || []); } catch (e) { console.error(e); } }
    }

    function reload() {
      return list(owner).then(function (l) {
        M.items = l;
        if (M.editing && M.editing !== '__novo' && !l.some(function (x) { return x.id === M.editing; })) M.editing = null;
        render(false);
        return l;
      }).catch(function (e) {
        listEl.replaceChildren();
        var box = el('div', 'cv-error-box', listEl);
        box.setAttribute('role', 'alert');
        el('span', '', box, (e && e.message) || 'Não consegui carregar as identidades.');
        var r = btn('cv-btn cv-btn--sm', box, 'Tentar de novo');
        r.addEventListener('click', reload);
      });
    }

    /**
     * Salva a edição aberta (se houver e se for válida). silent=true: chamado ao fechar o
     * modal — rascunho sem nome é descartado. Devolve false se a edição atual impede seguir.
     */
    function commitOpenEdit(silent) {
      if (!M.editing) return true;
      var id = M.editing, d = M.draft || { name: '', handle: '' };
      var err = validateIdentity(d);
      if (id === '__novo') {
        if (!String(d.name || '').trim()) { M.editing = null; M.draft = null; if (!silent) render(false); return true; }
        if (err) { if (!silent) { M.error = { id: id, msg: err }; render(true); } return silent; }
        M.editing = null; M.draft = null;
        run(create(owner, d).then(function () { carToast('Identidade criada'); }), silent);
        return true;
      }
      var cur = (M.items || []).find(function (x) { return x.id === id; });
      if (err) {
        if (silent) return true;                       // fechou com erro: descarta a edição
        M.error = { id: id, msg: err }; render(true); return false;
      }
      M.editing = null; M.draft = null;
      if (cur && (String(d.name).trim() !== cur.name || normalizeHandle(d.handle) !== (cur.handle || ''))) {
        run(update(owner, id, { name: String(d.name).trim(), handle: normalizeHandle(d.handle) })
          .then(function () { carToast('Identidade atualizada'); }), silent);
      } else if (!silent) render(false);
      return true;
    }

    function run(promise, silent) {
      M.busy = true;
      if (!silent) render(false);
      return promise.then(function () {
        M.busy = false;
        return reload().then(notify);
      }).catch(function (e) {
        M.busy = false;
        carToast((e && e.message) || 'Não foi possível salvar a identidade.', 'error');
        if (!silent) reload();
      });
    }

    function render(focusEdit) {
      if (!modal.isOpen()) return;
      var items = (M.items || []).slice();
      if (M.editing === '__novo') items.push({ id: '__novo', name: '', handle: '', count: 0, is_default: false, _draft: true });
      var focusAlvo = null;
      listEl.replaceChildren();
      add.disabled = M.busy;
      var unica = (M.items || []).length < 2;
      items.forEach(function (it) {
        var ed = M.editing === it.id;
        var row = el('div', 'cvi-row' + (ed ? ' is-editing' : ''), listEl);
        row.setAttribute('data-identity', it.id);
        var top = el('div', 'cvi-top', row);
        var av = el('span', 'cvi-av', top, initials(ed ? M.draft.name : it.name));
        av.setAttribute('aria-hidden', 'true');
        var info = el('span', 'cvi-info', top);
        var l1 = el('span', 'cvi-l1', info);
        el('strong', 'cvi-name', l1, (it.name || '').trim() || (it._draft ? 'Nova identidade' : 'Sem nome'));
        if (it.is_default) el('span', 'cvi-badge', l1, 'Padrão');
        el('span', 'cvi-l2', info, it._draft ? 'ainda não salva' : handleLabel(it.handle) + ' · ' + usageLabel(it.count));
        var tg = btn('cv-btn cv-btn--sm', top, ed ? 'Concluir' : 'Editar');
        tg.setAttribute('aria-expanded', ed ? 'true' : 'false');
        tg.disabled = M.busy;
        if (!ed) tg.setAttribute('aria-label', 'Editar ' + ((it.name || '').trim() || 'identidade'));
        tg.addEventListener('click', function () {
          if (ed) { commitOpenEdit(false); return; }
          if (!commitOpenEdit(false)) return;
          M.editing = it.id; M.draft = { name: it.name || '', handle: it.handle || '' };
          M.confirming = null; M.error = null;
          render(true);
        });
        if (!ed) return;

        var box = el('div', 'cvi-edit', row);
        var grid = el('div', 'cvi-fields', box);
        var idN = 'cvi-n-' + (++uid), idH = 'cvi-h-' + uid, idE = 'cvi-e-' + uid;
        var fN = el('div', 'cv-field', grid);
        var lN = el('label', 'cv-label', fN, 'Nome'); lN.htmlFor = idN;
        var inN = el('input', 'cv-input', fN);
        inN.id = idN; inN.type = 'text'; inN.maxLength = MAX_NAME; inN.placeholder = 'Como aparece no slide';
        inN.autocomplete = 'off'; inN.value = M.draft.name;
        var fH = el('div', 'cv-field', grid);
        var lH = el('label', 'cv-label', fH, '@ do Instagram'); lH.htmlFor = idH;
        var hw = el('span', 'cvi-at', fH);
        el('span', 'cvi-at-sym', hw, '@').setAttribute('aria-hidden', 'true');
        var inH = el('input', '', hw);
        inH.id = idH; inH.type = 'text'; inH.maxLength = MAX_HANDLE; inH.placeholder = 'perfil';
        inH.autocomplete = 'off'; inH.spellcheck = false; inH.setAttribute('autocapitalize', 'none');
        inH.value = M.draft.handle;
        var errEl = el('p', 'cv-error-text', box);
        errEl.id = idE; errEl.setAttribute('role', 'alert');
        function showErr(msg) {
          errEl.textContent = msg || '';
          errEl.hidden = !msg;
          var nomeVazio = msg === MSG_NOME;
          inN.setAttribute('aria-invalid', nomeVazio ? 'true' : 'false');
          if (nomeVazio) inN.setAttribute('aria-describedby', idE); else inN.removeAttribute('aria-describedby');
        }
        showErr(M.error && M.error.id === it.id ? M.error.msg : (M.draft.name.trim() || it._draft ? null : MSG_NOME));
        inN.addEventListener('input', function () {
          M.draft.name = inN.value; M.error = null;
          av.textContent = initials(inN.value);
          showErr(inN.value.trim() ? null : MSG_NOME);
        });
        inH.addEventListener('input', function () {
          var v = normalizeHandle(inH.value);
          if (v !== inH.value) inH.value = v;
          M.draft.handle = v; M.error = null; showErr(null);
        });
        [inN, inH].forEach(function (inp) {
          inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); commitOpenEdit(false); } });
        });
        if (focusEdit) focusAlvo = inN;

        if (it._draft) return;

        if (M.confirming === it.id) {
          var alvo = (M.items || []).find(function (x) { return x.id === M.reassign; }) || reassignTarget(M.items, it.id);
          if (alvo) M.reassign = alvo.id;
          var cf = el('div', 'cvi-confirm', box);
          cf.setAttribute('role', 'alert');
          var msg = el('span', '', cf, deleteMessage(it.count, alvo && alvo.name));
          var others = (M.items || []).filter(function (x) { return x.id !== it.id; });
          if (it.count && others.length > 1) {
            var idS = 'cvi-s-' + uid;
            var fs = el('div', 'cvi-reassign', cf);
            var ls = el('label', '', fs, 'Passar para'); ls.htmlFor = idS;
            var sel = el('select', 'cv-select', fs);
            sel.id = idS;
            others.forEach(function (x) {
              var op = el('option', '', sel, (x.name || 'Sem nome') + ' (' + handleLabel(x.handle) + ')');
              op.value = x.id;
            });
            sel.value = M.reassign;
            sel.addEventListener('change', function () {
              M.reassign = sel.value;
              var t = others.find(function (x) { return x.id === sel.value; });
              msg.textContent = deleteMessage(it.count, t && t.name);
            });
          }
          var bs = el('div', 'cvi-confirm-actions', cf);
          var yes = btn('cvi-danger-solid', bs, 'Excluir identidade');
          var no = btn('cv-btn cv-btn--sm', bs, 'Cancelar');
          yes.disabled = M.busy;
          yes.addEventListener('click', function () {
            if (M.busy || !M.reassign) return;
            M.confirming = null; M.editing = null; M.draft = null;
            run(remove(owner, it.id, M.reassign).then(function (r) {
              var n = r && r.moved;
              carToast(n ? 'Identidade excluída · ' + usageLabel(n) + ' ' + (n === 1 ? 'mudou' : 'mudaram') + ' de identidade' : 'Identidade excluída');
            }), false);
          });
          no.addEventListener('click', function () { M.confirming = null; render(false); tg.focus(); });
          if (focusEdit !== false) focusAlvo = yes;
        }

        var acts = el('div', 'cvi-actions', box);
        var mk = btn('cv-btn cv-btn--sm', acts, it.is_default ? 'É a padrão' : 'Tornar padrão');
        mk.disabled = !!it.is_default || M.busy;
        mk.addEventListener('click', function () {
          run(update(owner, it.id, { is_default: true }).then(function () {
            carToast('“' + ((it.name || '').trim() || 'Sem nome') + '” agora é a identidade padrão');
          }), false);
        });
        el('span', 'cvi-grow', acts);
        var del = btn('cvi-del', acts, 'Excluir');
        del.disabled = unica || M.busy;
        if (unica) del.title = MSG_UMA;
        if (unica) del.setAttribute('aria-describedby', idE + '-uma');
        if (unica) { var u = el('span', 'cv-sr-only', acts, MSG_UMA + '.'); u.id = idE + '-uma'; }
        del.addEventListener('click', function () {
          M.confirming = it.id; M.reassign = (reassignTarget(M.items, it.id) || {}).id || null;
          render(true);
        });
      });
      if (focusAlvo) { try { focusAlvo.focus(); } catch (e) { /* ok */ } }
    }

    listEl.appendChild((function () {
      var s = el('div', 'cvi-loading');
      s.setAttribute('role', 'status');
      el('span', 'cv-spinner', s).setAttribute('aria-hidden', 'true');
      el('span', '', s, 'Carregando identidades…');
      return s;
    })());
    reload();
    return { close: modal.close, reload: reload };
  }

  window.CarIdentities = {
    list: list, open: open, create: create, update: update, remove: remove,
    initials: initials, handleLabel: handleLabel, normalizeHandle: normalizeHandle,
    validateIdentity: validateIdentity, usageLabel: usageLabel, defaultOf: defaultOf,
    reassignTarget: reassignTarget, deleteMessage: deleteMessage
  };
})();
