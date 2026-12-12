/* Auto save: a form with data-autosave="<key>" keeps what is typed in this browser (localStorage) while the user
   types. If the page is closed, the power goes off or the session ends before Save, the typing comes back the
   next time the same form is opened, with a note and a "Discard" button.
   The draft is removed when the record is saved (the next page shows a green "saved" message) or on Discard.
   Passwords, files and hidden fields (security tokens) are never kept. Drafts older than 30 days are dropped. */
(function () {
  var T = window.T || function (s) { return s; };
  var AM = {
    'Your unsaved typing was restored (auto save).': 'ያልተቀመጠው የተየቡት ተመልሷል (ራስ-ሰር ማስቀመጥ)።',
    'Check it, then press Save.': 'ያረጋግጡ፣ ከዚያ አስቀምጥ ይጫኑ።', 'Discard': 'ሰርዝ',
    'Auto save is on: typing is kept on this computer until you save.': 'ራስ-ሰር ማስቀመጥ በርቷል፡ እስኪያስቀምጡ ድረስ የተየቡት በዚህ ኮምፒውተር ይቆያል።'
  };
  function A(s) { return (document.documentElement.lang === 'am' && AM[s]) || T(s); }
  var PREFIX = 'mizan-draft:', SENT = 'mizan-draft-sent', MAX_AGE = 30 * 864e5;

  function store() { try { return window.localStorage; } catch (e) { return null; } }
  function fields(form) {
    return Array.prototype.filter.call(form.elements, function (el) {
      return el.name && !el.disabled && /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) &&
        !/^(hidden|password|file|submit|button|reset)$/.test(el.type);
    });
  }
  function read(form) {
    var v = {};
    fields(form).forEach(function (el) {
      if (el.type === 'checkbox' || el.type === 'radio') { if (el.checked) v[el.name + '=' + el.value] = 1; }
      else v[el.name] = el.value;
    });
    return v;
  }
  function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
  function apply(form, v) {
    fields(form).forEach(function (el) {
      if (el.type === 'checkbox' || el.type === 'radio') { el.checked = !!v[el.name + '=' + el.value]; return; }
      if (!(el.name in v)) return;
      if (el.tagName === 'SELECT' && v[el.name] &&
          !Array.prototype.some.call(el.options, function (o) { return o.value === v[el.name]; })) {
        var o = document.createElement('option'); o.textContent = v[el.name]; o.value = v[el.name];
        el.insertBefore(o, el.lastElementChild && /\+/.test(el.lastElementChild.textContent) ? el.lastElementChild : null);
      }
      el.value = v[el.name];
    });
  }

  function init() {
    var ls = store();
    if (!ls) return;
    // a form was sent: when the next page says it was saved, its draft is no longer needed
    try {
      var sent = sessionStorage.getItem(SENT);
      if (sent) {
        sessionStorage.removeItem(SENT);
        if (document.querySelector('.flash.ok')) ls.removeItem(PREFIX + sent);
      }
    } catch (e) {}
    for (var i = ls.length - 1; i >= 0; i--) {  // forget very old drafts
      var k = ls.key(i);
      if (k && k.indexOf(PREFIX) === 0) {
        try { if (Date.now() - JSON.parse(ls.getItem(k)).at > MAX_AGE) ls.removeItem(k); } catch (e) { ls.removeItem(k); }
      }
    }
    Array.prototype.forEach.call(document.querySelectorAll('form[data-autosave]'), function (form) {
      var key = PREFIX + form.getAttribute('data-autosave'), start = read(form), timer;
      var draft = null;
      try { draft = JSON.parse(ls.getItem(key) || 'null'); } catch (e) {}
      if (draft && draft.v && !same(draft.v, start)) {
        apply(form, draft.v);
        var note = document.createElement('div');
        note.className = 'flash warn autosave-note';
        note.innerHTML = '<b></b> <span></span> <button type="button" class="light small"></button>';
        note.querySelector('b').textContent = A('Your unsaved typing was restored (auto save).');
        note.querySelector('span').textContent = A('Check it, then press Save.') + ' (' + new Date(draft.at).toLocaleString() + ')';
        note.querySelector('button').textContent = A('Discard');
        note.querySelector('button').onclick = function () {
          typed = false; ls.removeItem(key); apply(form, start); note.remove();
        };
        form.parentNode.insertBefore(note, form);
      }
      var hint = document.createElement('div');
      hint.className = 'muted autosave-hint';
      hint.style.fontSize = '.8rem';
      hint.textContent = A('Auto save is on: typing is kept on this computer until you save.');
      var actions = form.querySelector('.actions');
      (actions || form).appendChild(hint);
      var typed = !!draft;
      function save() {
        if (!typed) return;  // only once something was typed or changed
        try { ls.setItem(key, JSON.stringify({ at: Date.now(), v: read(form) })); } catch (e) {}
      }
      form.addEventListener('input', function () { typed = true; clearTimeout(timer); timer = setTimeout(save, 400); });
      form.addEventListener('change', function () { typed = true; save(); });
      form.addEventListener('submit', function (e) {
        save();
        setTimeout(function () {  // the checks in forms.js may stop the send: then nothing was sent
          if (e.defaultPrevented) return;
          try { sessionStorage.setItem(SENT, form.getAttribute('data-autosave')); } catch (x) {}
        }, 0);
      });
      window.addEventListener('pagehide', save);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
