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
