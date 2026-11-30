/* studio-status-legend: one-line task status legend under the search bar of Kitsu list pages (assets, shots, ...).
   Chips use each status colour; the text is the status "description" (Kitsu > Settings > Task Statuses), so a
   manager can reword it there without touching this file. Concept-only statuses are skipped. */
(function () {
  var ORDER = ['todo', 'ready', 'wip', 'rev', 'revision', 'approved'];
  var statuses = null, loading = false;

  function load() {
    if (loading || statuses) return;
    loading = true;
    fetch('/api/data/task-status', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : []; })
      .then(function (rows) {
        statuses = (rows || []).filter(function (s) { return s.description && !s.for_concept && !s.archived; });
        statuses.sort(function (a, b) {
          var i = ORDER.indexOf(String(a.short_name).toLowerCase()), j = ORDER.indexOf(String(b.short_name).toLowerCase());
          return (i < 0 ? 99 : i) - (j < 0 ? 99 : j);
        });
        loading = false; place();
      })
      .catch(function () { loading = false; });
  }

  function textColor(hex) {
    var h = String(hex || '#888').replace('#', '');
    if (h.length === 3) h = h.replace(/(.)/g, '$1$1');
    var r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
    return (r * 299 + g * 587 + b * 114) / 1000 > 160 ? '#222' : '#fff';
  }

  function build() {
    var bar = document.createElement('div');
    bar.className = 'studio-status-legend';
    bar.style.cssText = 'display:flex;flex-wrap:wrap;align-items:center;gap:4px 14px;margin:6px 0 2px;font-size:12px;line-height:1.4;opacity:.9';
    var lbl = document.createElement('span');
    lbl.textContent = 'Status:';
    lbl.style.cssText = 'font-weight:600;opacity:.7';
    bar.appendChild(lbl);
    statuses.forEach(function (s) {
      var item = document.createElement('span');
      item.style.cssText = 'display:inline-flex;align-items:center;gap:6px';
      item.title = s.name + ' - ' + s.description;
      var chip = document.createElement('span');
      chip.textContent = String(s.short_name).toUpperCase();
      chip.style.cssText = 'padding:1px 8px;border-radius:9px;font-size:11px;font-weight:600;letter-spacing:.02em;' +
        'background:' + s.color + ';color:' + textColor(s.color);
      var txt = document.createElement('span');
      txt.textContent = s.description;
      txt.style.cssText = 'opacity:.8';
      item.appendChild(chip); item.appendChild(txt);
      bar.appendChild(item);
    });
    return bar;
  }

  function place() {
    var lists = document.querySelectorAll('.page-header .query-list');
    if (!lists.length) return;
    if (!statuses) { load(); return; }
    if (!statuses.length) return;
    lists.forEach(function (q) {
      var next = q.nextElementSibling;
      if (next && next.classList && next.classList.contains('studio-status-legend')) return;
      q.parentNode.insertBefore(build(), q.nextSibling);
    });
  }

  var pending = false;
  new MutationObserver(function () {
    if (pending) return;
    pending = true;
    setTimeout(function () { pending = false; place(); }, 300);
  }).observe(document.documentElement, { childList: true, subtree: true });
})();
