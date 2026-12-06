/*
 * Search everywhere: one box for StudioHub and every app the person can open (design §7.4).
 * The hub's own screens and the bar inside every app use this same file:
 *     <script src="/_hub/search.js" defer></script>
 * It brings its own styles (/_hub/search.css), follows the page's data-theme, and adds
 * window.StudioHubSearch = { open(query?), close() }.
 *
 * Keys: Ctrl/Cmd + K opens it anywhere except while typing in an editor (rich text there
 * keeps Ctrl/Cmd + K for "insert link"); "/" opens it when the cursor isn't in a field.
 * Inside: arrows move, Enter opens (Ctrl/Cmd + Enter in a new tab), Esc closes.
 * Recent searches are kept in this browser only.
 */
(function () {
  'use strict';
  if (window.StudioHubSearch) return;

  var css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = '/_hub/search.css';
  document.head.appendChild(css);

  var MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  var RECENT = 'studiohub-recent-searches';
  var KINDS = { app: 'App', screen: 'StudioHub', person: 'Person' };

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') node.textContent = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { if (c) node.appendChild(c); });
    return node;
  }

  function recent() {
    try { return JSON.parse(localStorage.getItem(RECENT) || '[]').filter(function (s) { return typeof s === 'string'; }); }
    catch (e) { return []; }
  }
  function remember(q) {
    try {
      var list = [q].concat(recent().filter(function (s) { return s.toLowerCase() !== q.toLowerCase(); })).slice(0, 6);
      localStorage.setItem(RECENT, JSON.stringify(list));
    } catch (e) { /* private browsing */ }
  }

  var input = el('input', {
    class: 'shs-input', type: 'search', placeholder: 'Search everything…', autocomplete: 'off', spellcheck: 'false',
    role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'shs-list', 'aria-autocomplete': 'list',
    'aria-label': 'Search everything',
  });
  var list = el('div', { id: 'shs-list', class: 'shs-list', role: 'listbox', 'aria-label': 'Results' });
  var note = el('div', { class: 'shs-note', 'aria-live': 'polite' });
  var keys = el('div', { class: 'shs-keys' }, [
    el('span', { text: '↑↓ to move' }), el('span', { text: 'Enter to open' }), el('span', { text: 'Esc to close' }),
  ]);
  var box = el('div', { class: 'shs-box', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Search everything' }, [
    el('div', { class: 'shs-field' }, [el('span', { class: 'shs-glass', 'aria-hidden': 'true' }), input]), list, note, keys,
  ]);
  var shade = el('div', { class: 'shs', hidden: '' }, [box]);

  var options = [];   // [{node, link}]
  var active = -1;
  var timer = null;
  var asking = null;  // AbortController for the search in flight
  var opener = null;  // what had focus before, to return to

  function choose(i) {
    if (!options.length) return;
    active = (i + options.length) % options.length;
    options.forEach(function (o, n) { o.node.setAttribute('aria-selected', n === active ? 'true' : 'false'); });
    input.setAttribute('aria-activedescendant', options[active].node.id);
    options[active].node.scrollIntoView({ block: 'nearest' });
  }

  function go(option, newTab) {
    if (input.value.trim()) remember(input.value.trim());
    if (newTab) { window.open(option.link, '_blank', 'noopener'); return; }
    close();
    location.assign(option.link);
  }

  function option(item, group) {
    var id = 'shs-o' + options.length;
    var node = el('a', { id: id, class: 'shs-option', role: 'option', href: item.link, 'aria-selected': 'false' }, [
      el('span', { class: 'shs-title', text: item.title }),
      item.subtitle ? el('span', { class: 'shs-sub', text: item.subtitle }) : null,
      el('span', { class: 'shs-kind', text: item.kind || '' }),
    ]);
    var entry = { node: node, link: item.link };
    var index = options.length;
    node.addEventListener('mousemove', function () { if (active !== index) choose(index); });
    node.addEventListener('click', function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1) return; // the browser's own new tab
      e.preventDefault();
      go(entry, false);
    });
    options.push(entry);
    group.appendChild(node);
  }

  function group(name, icon) {
    var head = el('div', { class: 'shs-group', role: 'presentation' }, [
      icon ? el('img', { src: icon, alt: '' }) : null, el('span', { text: name }),
    ]);
    list.appendChild(head);
    return list;
  }

  function showRecent() {
    list.textContent = '';
    options = [];
    active = -1;
    input.removeAttribute('aria-activedescendant');
    var past = recent();
    note.textContent = past.length ? '' : 'Find invoices, bookings, people, pages and more in all your apps.';
    if (!past.length) return;
    var g = group('Recent searches');
    past.forEach(function (q) {
      option({ title: q, link: '#', kind: '' }, g);
      var o = options[options.length - 1];
      o.node.addEventListener('click', function (e) { e.preventDefault(); input.value = q; search(); });
      o.recent = q;
    });
  }

  function render(data) {
    list.textContent = '';
    options = [];
    active = -1;
    if (data.hub && data.hub.length) {
      var g = group('StudioHub');
      data.hub.forEach(function (item) { option({ title: item.title, subtitle: item.subtitle, link: item.link, kind: KINDS[item.type] || '' }, g); });
    }
    // Inside an app, its own results come first.
    var here = location.pathname.split('/')[1] || '';
    (data.groups || []).slice().sort(function (a, b) { return (b.app === here) - (a.app === here); }).forEach(function (app) {
      var g = group(app.name, app.icon);
      app.results.forEach(function (item) {
        option({ title: item.title, subtitle: item.subtitle, link: item.link, kind: item.type ? item.type.charAt(0).toUpperCase() + item.type.slice(1) : '' }, g);
      });
    });
    var slow = data.slow && data.slow.length ? ' ' + data.slow.join(', ') + " didn't answer in time." : '';
    note.textContent = (options.length ? '' : 'Nothing found for “' + data.query + '”.') + slow;
    if (options.length) choose(0); else input.removeAttribute('aria-activedescendant');
  }

  function search() {
    var q = input.value.trim();
    if (asking) asking.abort();
    if (!q) { showRecent(); return; }
    asking = window.AbortController ? new AbortController() : null;
    note.textContent = 'Searching…';
    fetch('/_hub/me/search?q=' + encodeURIComponent(q), {
      credentials: 'same-origin', headers: { Accept: 'application/json' }, signal: asking ? asking.signal : undefined,
    })
      .then(function (r) {
        if (r.status === 401) throw new Error('signed-out');
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      })
      .then(function (data) { if (input.value.trim() === q) render(data); })
      .catch(function (e) {
        if (e && e.name === 'AbortError') return;
        note.textContent = e && e.message === 'signed-out' ? 'Sign in again to search.' : "Search isn't working just now. Try again in a moment.";
      });
  }

  input.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(search, 150); });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); choose(active + 1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); choose(active - 1); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      clearTimeout(timer);
      var o = options[active];
      if (!o) { search(); return; }
      if (o.recent) { input.value = o.recent; search(); return; }
      go(o, e.ctrlKey || e.metaKey);
    } else if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'Tab') { e.preventDefault(); } // the box holds focus while it's open
  });
  shade.addEventListener('mousedown', function (e) { if (e.target === shade) close(); });

  function open(query) {
    if (!shade.parentNode) document.body.appendChild(shade);
    if (shade.hasAttribute('hidden')) opener = document.activeElement;
    shade.removeAttribute('hidden');
    document.documentElement.classList.add('shs-open');
    input.value = query || '';
    if (input.value) search(); else showRecent();
    input.focus();
    input.select();
  }

  function close() {
    if (shade.hasAttribute('hidden')) return;
    shade.setAttribute('hidden', '');
    document.documentElement.classList.remove('shs-open');
    if (asking) asking.abort();
    if (opener && opener.focus) { try { opener.focus(); } catch (e) { /* gone */ } }
  }

  /* Typing in a rich-text editor keeps Ctrl/Cmd + K (insert link); a plain field doesn't need it. */
  function inEditor(node) {
    for (var n = node; n && n.nodeType === 1; n = n.parentElement) {
      if (n.isContentEditable || n.getAttribute('data-own-shortcuts') !== null) return true;
    }
    return false;
  }
  function inField(node) {
    if (!node || node.nodeType !== 1) return false;
    var tag = node.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || inEditor(node);
  }

  document.addEventListener('keydown', function (e) {
    if (e.defaultPrevented || e.isComposing) return;
    var k = (e.key || '').toLowerCase();
    if (k === 'k' && (MAC ? e.metaKey : e.ctrlKey) && !e.altKey && !e.shiftKey) {
      if (inEditor(e.target)) return;
      e.preventDefault();
      if (shade.hasAttribute('hidden')) open(); else close();
    } else if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey && !inField(e.target) && shade.hasAttribute('hidden')) {
      e.preventDefault();
      open();
    }
  });

  window.StudioHubSearch = { open: open, close: close, shortcut: MAC ? '⌘K' : 'Ctrl K' };
})();
