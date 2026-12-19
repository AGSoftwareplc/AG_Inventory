/* Checks typed values before a form is sent: a wrong field gets a red outline and a short message under it.
   The server still checks everything; this only saves a round trip.
   Rules come from the HTML itself:
     required                      must be filled in (a list: something chosen)
     inputmode="decimal"           a number, not negative (commas allowed: 1,250.50)
     inputmode="numeric"           a whole number, not negative
     name="qty" or data-positive   more than 0
     data-allow-negative           a decimal that may be below 0
     data-need                     required only when its table row is used (product lines, bulk rows)
     type=email / date, min, max, pattern, maxlength: the browser's own checks
   A button with formnovalidate (or a form with data-novalidate) sends without checking.
   Unit lists (select[data-units]) end with "+ New unit…", which asks for a unit and adds it to every unit list
   on the page; the server adds it to the business's list when the record is saved. */
(function () {
  var NUM = /^[\d,]*\.?\d*$/;  // the server ignores the commas
  // Amharic for the messages made here (page text comes from lang/am.txt on the server)
  var AM = {
    'Required': 'መሞላት አለበት', 'Choose one': 'አንዱን ይምረጡ', 'Enter a whole number': 'ሙሉ ቁጥር ያስገቡ',
    'Enter a number': 'ቁጥር ያስገቡ', 'Cannot be below 0': 'ከ0 በታች መሆን አይችልም', 'Must be more than 0': 'ከ0 በላይ መሆን አለበት',
    'At most ': 'ቢበዛ ', 'Check this value': 'ይህን ዋጋ ያረጋግጡ', '+ New unit…': '+ አዲስ መለኪያ…',
    'New unit of measure (one short word, e.g. sack, roll, hour):': 'አዲስ የመለኪያ አሃድ (አንድ አጭር ቃል፣ ለምሳሌ ጆንያ፣ ጥቅል፣ ሰዓት):',
    'A unit is one short word: up to 20 letters, no commas.': 'መለኪያ አንድ አጭር ቃል ነው፤ እስከ 20 ፊደላት፣ ያለ ኮማ።',
    'No matching rows.': 'የሚዛመድ መስመር የለም።', '{} of {} rows': '{} / {} መስመሮች',
    'Click to sort': 'ለመደርደር ይጫኑ', 'Show password': 'የይለፍ ቃሉን አሳይ', 'Hide password': 'የይለፍ ቃሉን ደብቅ',
    'The cart is empty.': 'ጋሪው ባዶ ነው።', 'Saving…': 'በማስቀመጥ ላይ…',
    'Amount paid is less than the total. Choose a registered customer to sell on credit.':
      'የተከፈለው ገንዘብ ከጠቅላላው ያነሰ ነው። በዱቤ ለመሸጥ የተመዘገበ ደንበኛ ይምረጡ።',
    'You are not allowed to sell on credit. The full amount must be paid.':
      'በዱቤ ለመሸጥ አልተፈቀደልዎትም። ሙሉው ገንዘብ መከፈል አለበት።',
    'Cost {} is above the selling price {} by {}. Each one sold loses {}.':
      'ወጪው {} ከመሸጫ ዋጋው {} በ{} ይበልጣል። እያንዳንዱ ሲሸጥ {} ኪሳራ ያመጣል።',
    'The cost is {} times the selling price: check for extra zeros, or a whole pack or crate cost typed for one item.':
      'ወጪው የመሸጫ ዋጋውን {} እጥፍ ነው፤ ተጨማሪ ዜሮዎች ወይም የሙሉ ካርቶን/ሳጥን ወጪ ለአንድ እቃ ተጽፎ እንደሆነ ያረጋግጡ።',
    '{} above the selling price {}.': 'ወጪው በ{} ከመሸጫ ዋጋው {} ይበልጣል።',
    '{} times: extra zeros or a crate cost?': '{} እጥፍ፤ ተጨማሪ ዜሮ ወይስ የሳጥን ወጪ?',
    'Sold below cost: {} less than the cost {}.': 'ከወጪ በታች፦ ከወጪው በ{} ያነሰ (ወጪ {})።',
    'Some costs are above their selling prices:': 'አንዳንድ ወጪዎች ከመሸጫ ዋጋቸው ይበልጣሉ፦',
    'Some items are sold below cost:': 'አንዳንድ እቃዎች ከወጪ በታች እየተሸጡ ነው፦',
    '{} row(s) have a purchase cost above the selling price.': '{} መስመሮች የግዢ ወጪያቸው ከመሸጫ ዋጋው ይበልጣል።',
    'Press OK to save anyway, or Cancel to correct it.': 'ቢሆንም ለማስቀመጥ OK ይጫኑ፣ ለማስተካከል Cancel ይጫኑ።'
  };
  function T(s) { return (document.documentElement.lang === 'am' && AM[s]) || s; }
  // T with the {} parts filled in order: Tf('Cost {} …', a, b)
  function Tf(s) { var a = Array.prototype.slice.call(arguments, 1), i = 0; return T(s).replace(/\{\}/g, function () { return a[i++]; }); }
  window.T = T; window.Tf = Tf;

  function visible(el) {
    if (el.type === 'hidden' || el.disabled) return false;
    if (!el.offsetWidth && !el.offsetHeight && !el.getClientRects().length) return false;
    return getComputedStyle(el).visibility !== 'hidden';
  }
  function filled(el) { return String(el.value || '').trim() !== ''; }
  function rowUsed(el) {
    var tr = el.closest('tr');
    if (!tr) return true;
    return Array.prototype.some.call(tr.querySelectorAll('input, textarea, select[data-need]'), function (x) {
      return visible(x) && x.type !== 'checkbox' && x.type !== 'radio' && x.type !== 'button' && filled(x);
    });
  }
  function problem(el) {
    var v = String(el.value || '').trim(), mode = el.getAttribute('inputmode');
    var need = el.required || (el.hasAttribute('data-need') && rowUsed(el));
    if (el.type === 'checkbox' || el.type === 'radio') return el.checkValidity() ? '' : (el.validationMessage || T('Required'));
    if (!v) return T(need ? (el.tagName === 'SELECT' ? 'Choose one' : 'Required') : '');
    if (mode === 'decimal' || mode === 'numeric') {
      var neg = v.charAt(0) === '-', body = neg ? v.slice(1) : v;
      if (!NUM.test(body) || !/\d/.test(body)) return T(mode === 'numeric' ? 'Enter a whole number' : 'Enter a number');
      if (mode === 'numeric' && body.indexOf('.') >= 0) return T('Enter a whole number');
      var n = parseFloat(body.replace(/,/g, '')) * (neg ? -1 : 1);
      if (n < 0 && !el.hasAttribute('data-allow-negative')) return T('Cannot be below 0');
      if ((el.name === 'qty' || el.hasAttribute('data-positive')) && n <= 0) return T('Must be more than 0');
      if (el.dataset.max !== undefined && n > parseFloat(el.dataset.max)) return T('At most ') + el.dataset.max;
      return '';
    }
    if (!el.checkValidity()) return el.validationMessage || T('Check this value');
    return '';
  }
  function show(el, msg) {
    var box = el.nextElementSibling && el.nextElementSibling.classList.contains('ferr') ? el.nextElementSibling : null;
    el.classList.toggle('invalid', !!msg);
    if (msg) el.setAttribute('aria-invalid', 'true'); else el.removeAttribute('aria-invalid');
    if (msg && !box) { box = document.createElement('div'); box.className = 'ferr'; el.insertAdjacentElement('afterend', box); }
    if (box) { if (msg) box.textContent = msg; else box.remove(); }
  }
  function fields(form) {
    return Array.prototype.filter.call(form.elements, function (el) {
      return /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) && el.type !== 'submit' && el.type !== 'button' && visible(el);
    });
  }
  function check(form) {
    var first = null;
    fields(form).forEach(function (el) {
      var msg = problem(el);
      show(el, msg);
      if (msg && !first) first = el;
    });
    return first;
  }
  // our own messages replace the browser's bubbles
  function prepare(root) {
    (root.querySelectorAll ? root : document).querySelectorAll('form').forEach(function (f) { f.noValidate = true; });
  }
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (form.hasAttribute('data-novalidate') || (e.submitter && e.submitter.formNoValidate)) return;
    var first = check(form);
    if (first) {
      e.preventDefault();
      e.stopImmediatePropagation();
      first.scrollIntoView({block: 'center', behavior: 'smooth'});
      try { first.focus({preventScroll: true}); } catch (err) { first.focus(); }
      return;
    }
    // cost above the selling price is allowed, but only after the user has seen the difference and said OK
    var warns = priceWarnings(form);
    if (warns.length && !confirm(T(form.hasAttribute('data-pc-sale') ? 'Some items are sold below cost:' : 'Some costs are above their selling prices:') +
                                 '\n\n' + warns.join('\n') + '\n\n' + T('Press OK to save anyway, or Cancel to correct it.'))) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  }, true);

  /* ---- cost above the selling price (e.g. 4,000 cost for a 100 price: extra zeros, or a crate cost for one bottle).
     Mark the two values with data-pc="cost" and data-pc="price" in the same table row (or form, outside tables).
     The value is read from an input, from data-v on any element, or from the chosen option's data-pc-cost /
     data-pc-price on a product list. A note with the difference appears after the element marked data-pc-note
     (else after the last data-pc input), and saving asks to confirm. data-pc-sale on the form = selling
     (price typed against a known cost): the note says "sold below cost". Never blocks. */
  function pcNum(v) { v = parseFloat(String(v == null ? '' : v).replace(/,/g, '')); return isNaN(v) ? null : v; }
  function pcFmt(v) { return v.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
  function pcVal(el, kind) {
    if (!el) return null;
    if (el.tagName === 'SELECT') { var o = el.selectedOptions[0]; return o && o.value ? pcNum(o.getAttribute('data-pc-' + kind)) : null; }
    if (el.hasAttribute('data-v')) return pcNum(el.getAttribute('data-v'));
    return pcNum(el.value);
  }
  function pcPair(scope, kind) {
    var els = scope.querySelectorAll('[data-pc="' + kind + '"], select[data-pc="product"]'), v = null;
    Array.prototype.forEach.call(els, function (el) { if (v === null) v = pcVal(el, kind); });
    return v;
  }
  function priceNote(cost, price, sale, short) {
    if (cost === null || price === null || !(cost > price) || cost <= 0) return '';
    var d = cost - price, x = price > 0 && cost >= 10 * price;
    if (sale) return Tf('Sold below cost: {} less than the cost {}.', pcFmt(d), pcFmt(cost));
    if (short)  // narrow table cells: the full text comes in the box shown on saving
      return Tf('{} above the selling price {}.', pcFmt(d), pcFmt(price)) +
             (x ? ' ' + Tf('{} times: extra zeros or a crate cost?', Math.round(cost / price).toLocaleString('en-US')) : '');
    var msg = Tf('Cost {} is above the selling price {} by {}. Each one sold loses {}.', pcFmt(cost), pcFmt(price), pcFmt(d), pcFmt(d));
    if (x)
      msg += ' ' + Tf('The cost is {} times the selling price: check for extra zeros, or a whole pack or crate cost typed for one item.',
                      Math.round(cost / price).toLocaleString('en-US'));
    return msg;
  }
  function pcScopes(form) {
    var seen = [];
    Array.prototype.forEach.call(form.querySelectorAll('[data-pc]'), function (el) {
      var sc = el.closest('tr') || form;
      if (seen.indexOf(sc) < 0) seen.push(sc);
    });
    return seen;
  }
  function pcUpdate(scope, form, full) {
    var sale = form && form.hasAttribute('data-pc-sale'), cost = pcPair(scope, 'cost'), price = pcPair(scope, 'price');
    var msg = priceNote(cost, price, sale, scope.tagName === 'TR'), whole = full ? priceNote(cost, price, sale) : msg;
    var at = scope.querySelector('[data-pc-note]');
    if (!at) { var ins = scope.querySelectorAll('input[data-pc]'); at = ins[ins.length - 1]; }
    if (!at) return whole;
    var box = at.parentNode.querySelector('.pcwarn');
    if (msg && !box) { box = document.createElement('div'); box.className = 'pcwarn'; at.insertAdjacentElement('afterend', box); }
    if (box) { if (msg) box.textContent = '⚠ ' + msg; else box.remove(); }
    return whole;
  }
  function priceWarnings(form) {
    var out = [];
    pcScopes(form).forEach(function (sc) {
      var msg = pcUpdate(sc, form, true);
      if (!msg) return;
      var name = '', sel = sc.querySelector('select[data-pc="product"], [name=pid]'), nm = sc.querySelector('[name=name]');
      if (sel && sel.selectedOptions && sel.selectedOptions[0]) name = sel.selectedOptions[0].text.split(' (')[0];
      else if (nm && nm.value) name = nm.value;
      out.push('• ' + (name ? name + ': ' : '') + msg);
    });
    return out;
  }
  window.priceNote = priceNote;
  function pcLive(e) {
    var el = e.target;
    if (!el.form || !el.closest) return;
    var sc = el.closest('tr') || el.form;
    if (sc.querySelector('[data-pc]')) pcUpdate(sc, el.form);
  }
  document.addEventListener('input', pcLive);
  document.addEventListener('change', pcLive);
  // once a field was marked, it is checked again while typing so the red goes as soon as it is right
  function recheck(e) {
    var el = e.target;
    if (!el.form || !/^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName)) return;
    if (el.classList.contains('invalid')) show(el, problem(el));
    var tr = el.closest('tr');  // a row's other fields may now be needed, or no longer needed
    if (tr) tr.querySelectorAll('.invalid').forEach(function (x) { if (x !== el) show(x, visible(x) ? problem(x) : ''); });
  }
  document.addEventListener('input', recheck);
  document.addEventListener('change', recheck);
  document.addEventListener('focusout', function (e) {
    var el = e.target;
    if (el.form && /^(INPUT|TEXTAREA)$/.test(el.tagName) && filled(el)) show(el, problem(el));
  });

  // ---- unit lists with "+ New unit…"
  var NEW = '__new_unit__';
  function addNewOption(sel) {
    if (sel.querySelector('option[value="' + NEW + '"]')) return;
    var o = document.createElement('option'); o.value = NEW; o.textContent = T('+ New unit…');
    sel.appendChild(o);
    sel.dataset.last = sel.value;
  }
  function unitLists(root) {
    (root.querySelectorAll ? root : document).querySelectorAll('select[data-units]').forEach(addNewOption);
  }
  document.addEventListener('focusin', function (e) {
    if (e.target.matches && e.target.matches('select[data-units]')) e.target.dataset.last = e.target.value;
  });
  document.addEventListener('change', function (e) {
    var sel = e.target;
    if (!sel.matches || !sel.matches('select[data-units]')) return;
    if (sel.value !== NEW) { sel.dataset.last = sel.value; return; }
    var u = (window.prompt(T('New unit of measure (one short word, e.g. sack, roll, hour):')) || '').replace(/\s+/g, ' ').trim();
    if (!u) { sel.value = sel.dataset.last || ''; return; }
    if (u.indexOf(',') >= 0 || u.length > 20) {
      alert(T('A unit is one short word: up to 20 letters, no commas.'));
      sel.value = sel.dataset.last || ''; return;
    }
    document.querySelectorAll('select[data-units], template').forEach(function (s) {
      var lists = s.tagName === 'TEMPLATE' ? s.content.querySelectorAll('select[data-units]') : [s];
      Array.prototype.forEach.call(lists, function (l) {
        var have = Array.prototype.some.call(l.options, function (o) { return o.value.toLowerCase() === u.toLowerCase(); });
        if (have) return;
        var o = document.createElement('option'); o.value = u; o.textContent = u;
        var nw = l.querySelector('option[value="' + NEW + '"]');
        l.insertBefore(o, nw);
      });
    });
    Array.prototype.forEach.call(sel.options, function (o) { if (o.value.toLowerCase() === u.toLowerCase()) sel.value = o.value; });
    sel.dataset.last = sel.value;
    sel.dispatchEvent(new Event('input', {bubbles: true}));
  });

  // ---- an eye button on every password box shows or hides what was typed
  function eyes(root) {
    (root.querySelectorAll ? root : document).querySelectorAll('input[type=password]:not([data-eye])').forEach(function (el) {
      el.setAttribute('data-eye', '1');
      var wrap = document.createElement('span'); wrap.className = 'pwwrap';
      el.parentNode.insertBefore(wrap, el);
      var b = document.createElement('button'); b.type = 'button'; b.className = 'pweye'; b.tabIndex = -1;
      b.textContent = '👁'; b.title = T('Show password'); b.setAttribute('aria-label', b.title);
      b.onclick = function () {
        var show = el.type === 'password';
        el.type = show ? 'text' : 'password';
        b.textContent = show ? '🙈' : '👁'; b.title = T(show ? 'Hide password' : 'Show password');
        b.setAttribute('aria-label', b.title); el.focus();
      };
      wrap.appendChild(b); wrap.appendChild(el);  // button first, so a red-outline message still follows the box
    });
  }

  /* Search boxes on list pages (templates/_find.html): hide the rows of the next table that do not contain
     every typed word. Header rows, the "nothing yet" row and total rows are left alone. */
  function finds(root) {
    (root.querySelectorAll ? root.querySelectorAll('input[data-find]') : []).forEach(function (inp) {
      if (inp.dataset.ready) return; inp.dataset.ready = '1';
      var box = inp.closest('.find'), next = box && box.nextElementSibling;
      var table = next && (next.tagName === 'TABLE' ? next : next.querySelector('table'));
      if (!table) return;
      var note = document.createElement('div'); note.className = 'muted findnote'; box.appendChild(note);
      function rowText(tr) {
        var t = tr.textContent;
        tr.querySelectorAll('input:not([type=hidden]), select, textarea').forEach(function (x) {
          t += ' ' + (x.tagName === 'SELECT' ? (x.options[x.selectedIndex] || {}).text || '' : x.value);
        });
        return t.toLowerCase();
      }
      function run() {
        var words = inp.value.toLowerCase().split(/\s+/).filter(Boolean), shown = 0, all = 0;
        Array.prototype.forEach.call(table.rows, function (tr) {
          if (tr.querySelector('th') || tr.classList.contains('total')) return;
          if (tr.cells.length === 1 && tr.cells[0].colSpan > 1 && tr.cells[0].classList.contains('muted')) return;
          all++;
          var t = rowText(tr), ok = words.every(function (w) { return t.indexOf(w) >= 0 || t.replace(/,/g, '').indexOf(w) >= 0; });
          tr.style.display = ok ? '' : 'none'; if (ok) shown++;
        });
        note.textContent = !words.length ? '' : (shown ? T('{} of {} rows').replace('{}', shown).replace('{}', all) : T('No matching rows.'));
      }
      inp.addEventListener('input', run);
      inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') e.preventDefault(); if (e.key === 'Escape') { inp.value = ''; run(); } });
      if (inp.value) run();  // the browser kept the typed words after "Back"
    });
  }

  /* Column sorting on every list: click (or tap, or Enter) a column heading to sort A→Z / smallest first,
     again for Z→A / largest first, a third time for the page's own order. The choice is remembered per page.
     Sorts the rows on the page; a row that belongs to the one above it (e.g. its serial numbers) moves with it,
     and totals at the bottom stay at the bottom. Left alone: tables with boxes to type in (line editors,
     counts), tables in the help, and tables with class "nosort". */
  var SORTKEY = 'mzsort:' + location.pathname + ':';
  function cleanNum(s, loose) {
    var t = s.replace(/−/g, '-').replace(/[,\s\u00a0]/g, '');
    if (/^[+-]?\d+(\.\d+)?%?$/.test(t)) return parseFloat(t);
    if (loose) { var m = t.match(/^[^\d+-]*([+-]?\d+(\.\d+)?)/); if (m) return parseFloat(m[1]); }
    return null;
  }
  function sorts(root) {
    if (!root.querySelectorAll) return;
    Array.prototype.forEach.call(document.querySelectorAll('table'), function (table, tIndex) {
      if (table.dataset.sortReady || table.classList.contains('nosort') || table.closest('dialog, .nosort, .helptext')) return;
      var rows = Array.prototype.slice.call(table.rows);
      var head = rows.filter(function (r) { return r.cells.length && Array.prototype.every.call(r.cells, function (c) { return c.tagName === 'TH'; }); });
      head = head[head.length - 1];
      if (!head) return;
      var cols = [], pos = 0;
      Array.prototype.forEach.call(head.cells, function (th) {
        if (th.colSpan === 1 && th.textContent.trim()) cols.push({th: th, i: pos});
        pos += th.colSpan;
      });
      var ncols = pos;
      function isData(r) {
        if (r.rowIndex <= head.rowIndex) return false;
        if (r.classList.contains('total') || r.querySelector('th')) return false;
        return r.cells.length === ncols && Array.prototype.every.call(r.cells, function (c) { return c.colSpan === 1 && c.rowSpan === 1; });
      }
      var data = rows.filter(function (r) { return r.rowIndex > head.rowIndex && isData(r); });
      if (data.length < 2 || cols.length === 0) return;
      // boxes that belong to a form around the whole table (line editors, counts) must keep their order;
      // a small form inside one row (rename, reverse) moves with its row
      if (data.some(function (r) {
        return Array.prototype.some.call(r.querySelectorAll('input:not([type=hidden]):not([type=checkbox]), select, textarea'),
          function (x) { return !x.form || !r.contains(x.form); });
      })) return;
      var parent = data[0].parentNode;
      if (data.some(function (r) { return r.parentNode !== parent; })) return;
      table.dataset.sortReady = '1';
      // groups: a data row plus the non-data rows right under it, up to the next data row
      var groups = [], foot = [], last = data[data.length - 1];
      Array.prototype.forEach.call(parent.rows, function (r) {
        if (r.rowIndex <= head.rowIndex) return;
        if (isData(r)) groups.push({rows: [r], n: groups.length});
        else if (groups.length && r.rowIndex < last.rowIndex) groups[groups.length - 1].rows.push(r);
        else if (groups.length) foot.push(r);
      });
      var state = {col: -1, dir: 0};
      function apply(save) {
        cols.forEach(function (c) {
          c.th.setAttribute('aria-sort', c.i === state.col ? (state.dir > 0 ? 'ascending' : 'descending') : 'none');
        });
        var c = cols.filter(function (x) { return x.i === state.col; })[0];
        var loose = c && c.th.classList.contains('n');
        var keyed = groups.map(function (g) {
          if (!c) return {g: g, k: null};
          var cell = g.rows[0].cells[c.i], s = (cell.dataset.sort || cell.textContent).trim();
          return {g: g, k: s === '' || s === '—' || s === '-' ? null : (cleanNum(s, loose) !== null ? cleanNum(s, loose) : s.toLowerCase())};
        });
        keyed.sort(function (a, b) {
          if (!c) return a.g.n - b.g.n;
          if (a.k === null || b.k === null) return a.k === b.k ? a.g.n - b.g.n : (a.k === null ? 1 : -1);  // empty cells last
          var r;
          if (typeof a.k === 'number' && typeof b.k === 'number') r = a.k - b.k;
          else if (typeof a.k === 'number' || typeof b.k === 'number') r = typeof a.k === 'number' ? -1 : 1;
          else r = a.k.localeCompare(b.k, undefined, {numeric: true, sensitivity: 'base'});
          return r * state.dir || a.g.n - b.g.n;
        });
        var anchor = foot.length ? foot[0] : null;
        keyed.forEach(function (x) { x.g.rows.forEach(function (r) { parent.insertBefore(r, anchor); }); });
        if (save) try {
          if (c) localStorage.setItem(SORTKEY + tIndex, state.col + ':' + state.dir); else localStorage.removeItem(SORTKEY + tIndex);
        } catch (e) { /* private mode: not remembered */ }
      }
      cols.forEach(function (c) {
        var th = c.th;
        th.classList.add('sortable'); th.tabIndex = 0; th.title = T('Click to sort');
        function go() {
          if (state.col !== c.i) state = {col: c.i, dir: 1};
          else if (state.dir > 0) state.dir = -1;
          else state = {col: -1, dir: 0};
          apply(true);
        }
        th.addEventListener('click', function (e) { if (!e.target.closest('a, button, input, select')) go(); });
        th.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
      });
      var saved = null;
      try { saved = (localStorage.getItem(SORTKEY + tIndex) || '').split(':'); } catch (e) { /* ignore */ }
      if (saved && saved.length === 2 && cols.some(function (c) { return c.i === +saved[0]; }) && Math.abs(+saved[1]) === 1) {
        state = {col: +saved[0], dir: +saved[1]}; apply(false);
      } else cols.forEach(function (c) { c.th.setAttribute('aria-sort', 'none'); });
    });
  }

  function pcInit() { document.querySelectorAll('form').forEach(function (f) { pcScopes(f).forEach(function (sc) { pcUpdate(sc, f); }); }); }
  window.pcInit = pcInit;
  function init() { prepare(document); unitLists(document); eyes(document); finds(document); sorts(document); pcInit(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
  // rows and forms added later by page scripts (product lines, bulk rows) get the same treatment
  new MutationObserver(function (list) {
    list.forEach(function (m) {
      m.addedNodes.forEach(function (n) {
        if (n.nodeType !== 1) return;
        if (n.tagName === 'FORM') n.noValidate = true; else prepare(n);
        if (n.matches('select[data-units]')) addNewOption(n); else unitLists(n);
      });
    });
  }).observe(document.documentElement, {childList: true, subtree: true});
  window.formCheck = check;
})();
