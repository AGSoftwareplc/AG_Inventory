/* Long help lines on a page show one line with "More ▾"; a click opens the whole text (static/ui.js).
   Only plain hint text is folded: p.muted / div.muted / p.hint inside the page, never inside tables or forms' labels. */
(function () {
  var am = document.documentElement.lang === 'am';
  var MORE = am ? 'ተጨማሪ ▾' : 'More ▾', LESS = am ? 'ያንሱ ▴' : 'Less ▴';
  function fold() {
    document.querySelectorAll('main p.muted, main div.muted, main p.hint').forEach(function (el) {
      if (el.closest('table, label, .receipt, .tiles, .dashbar, .print-only, .noclamp') || el.querySelector('input, select, textarea, button')) return;
      if (el.textContent.trim().length < 110) return;
      el.classList.add('clamp');
      if (el.scrollHeight <= el.clientHeight + 2) { el.classList.remove('clamp'); return; }  // fits on one line anyway
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'morebtn'; b.textContent = MORE;
      b.onclick = function () { var open = el.classList.toggle('clamp'); b.textContent = open ? MORE : LESS; };
      el.insertAdjacentElement('afterend', b);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fold); else fold();
})();

/* Help / user manual by category: the topic list gets a coloured heading per area of work (sections carry data-cat),
   and the printable manual page gets a contents list in the same groups. */
(function () {
  var am = document.documentElement.lang === 'am';
  var CATS = [['main', am ? 'መጀመሪያ' : 'Start'], ['selling', am ? 'ሽያጭ' : 'Selling'],
    ['projects', am ? 'ፕሮጀክቶች እና ትዕዛዞች' : 'Projects & orders'], ['buying', am ? 'ግዢ' : 'Buying'],
    ['stock', am ? 'ክምችት' : 'Stock'], ['money', am ? 'ገንዘብ እና ሪፖርቶች' : 'Money & reports'],
    ['admin', am ? 'አስተዳደር' : 'Administration']];
  function catOf(id) { var s = document.getElementById(id); return (s && s.dataset.cat) || 'main'; }
  function groupNav(nav) {
    if (nav.dataset.grouped || !nav.childElementCount) return;
    nav.dataset.grouped = '1';
    var btns = Array.prototype.slice.call(nav.querySelectorAll('button'));
    CATS.forEach(function (c) {
      var mine = btns.filter(function (b) { return catOf(b.dataset.for) === c[0]; });
      if (!mine.length) return;
      var h = document.createElement('div'); h.className = 'hcat c-' + c[0]; h.textContent = c[1]; nav.appendChild(h);
      mine.forEach(function (b) { b.classList.add('c-' + c[0]); nav.appendChild(b); });
    });
  }
  function start() {
    var nav = document.getElementById('helpnav');
    if (nav) { groupNav(nav); new MutationObserver(function () { groupNav(nav); }).observe(nav, { childList: true }); }
    var man = document.querySelector('.manual:not(.badge)');
    if (man && !man.querySelector('.mtoc')) {
      var toc = document.createElement('div'); toc.className = 'mtoc';
      CATS.forEach(function (c) {
        var secs = man.querySelectorAll('section[data-cat="' + c[0] + '"]');
        if (!secs.length) return;
        var box = document.createElement('div'); box.className = 'c-' + c[0];
        var h = document.createElement('b'); h.textContent = c[1]; box.appendChild(h);
        secs.forEach(function (s) { var a = document.createElement('a'); a.href = '#' + s.id; a.textContent = s.dataset.title; box.appendChild(a); });
        toc.appendChild(box);
      });
      man.insertBefore(toc, man.firstChild);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();

/* Form pop-ups (dialog.formpop), e.g. "+ Add business": opened by their button; opened again by themselves when the
   form came back with an error (data-open) or when the link ends in #new (Platform dashboard "+ New business"). */
(function () {
  function start() {
    document.querySelectorAll('dialog.formpop').forEach(function (d) {
      if (d.open || !d.showModal) return;
      if (d.dataset.open || (location.hash === '#new' && d.id === 'newbiz')) {
        if (d.dataset.open) {  // the form came back with an error: show the message inside the pop-up too
          var body = d.querySelector('.popbody');
          document.querySelectorAll('main .flash.error').forEach(function (m) { body.insertBefore(m.cloneNode(true), body.firstChild); });
        }
        d.showModal();
        var first = d.querySelector('input:not([type=hidden]):not([type=checkbox])');
        if (first) first.focus();
      }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
