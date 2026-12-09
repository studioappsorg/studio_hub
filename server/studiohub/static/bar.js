/*
 * The StudioHub bar: a slim strip at the top of every Studio app, with the app switcher,
 * search everywhere (/_hub/search.js: Ctrl/Cmd + K or "/"), and icons for
 * Appearance, your account and Sign out. An app includes it with
 *     <script src="/_hub/bar.js" defer></script>
 * It needs nothing from the app: its styles (bar.css) come in the same file, so nothing is ever
 * drawn without them, and it follows the page's data-theme="light|dark".
 *
 * Appearance and Your account open in a box over the page, so nobody loses their place. The box
 * holds the hub's own screen, in a frame (window.StudioHubBar, which that screen talks back to).
 *
 * The hub's own pages (<html data-hub>) load this too, and show the bar once someone's signed in.
 *
 * The bar takes room at the top of the page, so an app laid out to fill the window (100vh)
 * would scroll by the bar's height. While the bar is there, <html> has the class "studiohub"
 * and the variable --studiohub-bar holds its height, so full-height layouts can subtract it:
 *     height: calc(100dvh - var(--studiohub-bar, 0px));
 * Without the hub the variable is unset and the fallback (0px) applies.
 */
(function () {
  'use strict';
  if (document.getElementById('studiohub-bar')) return;

  var root = document.documentElement, onHub = root.hasAttribute('data-hub');
  if (onHub && window.parent !== window) return;  // in a box already

  var styles = new CSSStyleSheet();
  styles.replaceSync(window.StudioBarStyles);
  // Before the look's, so a person's own colours win.
  document.adoptedStyleSheets = [styles].concat(Array.prototype.slice.call(document.adoptedStyleSheets));

  // An app draws itself in pieces: show it when it's finished moving about, or soon anyway.
  function settle() {
    var app = document.getElementById('app');
    if (!app) return;
    var quiet = null, watch = null;
    var show = function () {
      clearTimeout(quiet);
      clearTimeout(latest);
      if (watch) watch.disconnect();
      root.classList.remove('studiohub-wait');
    };
    var wait = function () {
      if (!app.firstElementChild) return;
      clearTimeout(quiet);
      quiet = setTimeout(show, 120);
    };
    var latest = setTimeout(show, 1200);
    root.classList.add('studiohub-wait');
    watch = new MutationObserver(wait);
    watch.observe(app, { childList: true, subtree: true });
    wait();
  }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') node.textContent = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { node.appendChild(c); });
    return node;
  }

  function json(url, options) {
    return fetch(url, Object.assign({ credentials: 'same-origin', headers: { Accept: 'application/json' } }, options))
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.status === 204 ? null : r.json(); });
  }

  var here = location.pathname.split('/')[1] || '';
  var menu = el('div', { class: 'shb-menu', role: 'menu', hidden: '' });
  var switcher = el('button', { type: 'button', class: 'shb-switch', 'aria-haspopup': 'true', 'aria-expanded': 'false' }, [
    el('span', { class: 'shb-grid', 'aria-hidden': 'true' }),
    el('span', { class: 'shb-brand', text: 'Studio Apps' }),
  ]);
  var MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  var finder = el('button', {
    type: 'button', class: 'shb-search', hidden: '',
    title: 'Search everything (' + (MAC ? '⌘K' : 'Ctrl+K') + ' or /)', 'aria-keyshortcuts': MAC ? 'Meta+K /' : 'Control+K /',
  }, [
    el('span', { class: 'shb-glass', 'aria-hidden': 'true' }),
    el('span', { class: 'shb-search-label', text: 'Search' }),
    el('kbd', { class: 'shb-kbd', text: MAC ? '⌘K' : 'Ctrl K' }),
  ]);
  finder.addEventListener('click', function () { if (window.StudioHubSearch) window.StudioHubSearch.open(); });
  /** A line drawing in the colour of the text around it. */
  function drawing(paths) {
    var NS = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('width', '18');
    svg.setAttribute('height', '18');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    paths.forEach(function (d) {
      var path = document.createElementNS(NS, 'path');
      path.setAttribute('d', d);
      svg.appendChild(path);
    });
    return svg;
  }
  /** What an icon is for: read out, and shown when it's pointed at or tabbed to. */
  function says(node, words) {
    node.setAttribute('aria-label', words);
    node.setAttribute('data-tip', words);
  }
  function icon(tag, attrs, words, paths) {
    var node = el(tag, Object.assign({ class: 'shb-icon' }, attrs), [drawing(paths)]);
    says(node, words);
    return node;
  }
  var look = icon('a', { href: '/me/appearance' }, 'Appearance', [
    'M12 3a9 9 0 0 0 0 18c1.5 0 2.2-1 2.2-2 0-1.4-1-1.7-1-2.9 0-.9.7-1.6 1.7-1.6H17a4 4 0 0 0 4-4C21 6.2 17 3 12 3z',
    'M7.5 12.5h.01', 'M9 8h.01', 'M14 7h.01', 'M17.5 10h.01',
  ]);
  var who = icon('a', { href: '/me' }, 'Your account', [
    'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z', 'M4.5 20.5a7.5 7.5 0 0 1 15 0',
  ]);
  var out = icon('button', { type: 'button' }, 'Sign out', [
    'M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4', 'M15 16l4-4-4-4', 'M19 12H9.5',
  ]);
  var bar = el('div', { id: 'studiohub-bar', class: 'shb', role: 'navigation', 'aria-label': 'Studio Apps' }, [
    el('div', { class: 'shb-left' }, [switcher, menu, finder]),
    el('div', { class: 'shb-right' }, [look, who, out]),
  ]);

  // ---- The box ------------------------------------------------------------------------------

  var box = null, revealing = null;
  function openBox(href, title) {
    if (box) return;
    var close = el('button', { type: 'button', class: 'shb-box-close', 'aria-label': 'Close', text: '×' });
    var frame = el('iframe', { class: 'shb-box-frame', src: href, title: title });
    box = el('dialog', { class: 'shb-box' + (href === '/me' ? ' shb-box--short' : ''), 'aria-label': title }, [
      el('div', { class: 'shb-box-head' }, [el('strong', { text: title }), close]), frame,
    ]);
    close.addEventListener('click', closeBox);
    box.addEventListener('cancel', function (e) { e.preventDefault(); closeBox(); });
    document.body.appendChild(box);
    box.showModal();
    // Shown when the screen inside says it's drawn (ready), or soon anyway.
    revealing = setTimeout(ready, 2500);
  }
  function ready() {
    clearTimeout(revealing);
    if (box) box.classList.add('is-ready');
  }
  function closeBox() {
    clearTimeout(revealing);
    if (!box) return;
    box.close();
    box.remove();
    box = null;
  }
  function opens(link, title) {
    link.setAttribute('aria-haspopup', 'dialog');
    link.addEventListener('click', function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;  // a new tab, if they ask for one
      e.preventDefault();
      e.stopPropagation();
      open(false);
      openBox(link.getAttribute('href'), title);
    });
  }
  opens(look, 'Appearance');
  opens(who, 'Your account');

  function open(show) {
    if (show) menu.removeAttribute('hidden'); else menu.setAttribute('hidden', '');
    switcher.setAttribute('aria-expanded', show ? 'true' : 'false');
  }
  switcher.addEventListener('click', function (e) { e.stopPropagation(); open(menu.hasAttribute('hidden')); });
  document.addEventListener('click', function (e) { if (!bar.contains(e.target)) open(false); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') open(false); });

  var csrf = null;
  out.addEventListener('click', function () {
    json('/_hub/logout', { method: 'POST', headers: { 'X-CSRF-Token': csrf || '', Accept: 'application/json' } })
      .catch(function () {})
      .then(function () { location.assign('/'); });
  });

  var sizes = null;
  function measure() {
    if (!bar.isConnected) return;
    document.documentElement.style.setProperty('--studiohub-bar', bar.getBoundingClientRect().height + 'px');
  }

  function hide() {
    closeBox();
    bar.remove();
    menu.textContent = '';
    root.classList.remove('studiohub');
    root.style.removeProperty('--studiohub-bar');
  }

  function start() {
    if (bar.isConnected) return;
    document.body.insertBefore(bar, document.body.firstChild);
    document.documentElement.classList.add('studiohub');
    measure();
    if (!sizes && window.ResizeObserver) { sizes = new ResizeObserver(measure); sizes.observe(bar); }
    json('/_hub/session').then(function (s) {
      if (!s || !s.user) return;
      csrf = s.csrf_token;
      window.StudioLook.sync(s.look);
      // The app's own light/dark switch was pressed: remember it for every app.
      window.StudioLook.onSwitch = function (mode) {
        json('/_hub/me/look', {
          method: 'PATCH', body: JSON.stringify({ mode: mode }),
          headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json', Accept: 'application/json' },
        }).catch(function () {});
      };
      says(who, 'Your account: ' + (s.user.name || s.user.email) + ' · ' + s.account.display_name);
      // Search everywhere: the same box as on the hub's own screens.
      if (window.StudioHubSearch) finder.removeAttribute('hidden');
      else {
        var script = el('script', { src: '/_hub/search.js', defer: '' });
        script.addEventListener('load', function () { finder.removeAttribute('hidden'); });
        document.head.appendChild(script);
      }
      return json('/_hub/me/apps');
    }).then(function (apps) {
      if (!apps || menu.firstChild) return;
      menu.appendChild(el('a', { class: 'shb-item', role: 'menuitem', href: '/' }, [el('span', { text: 'All apps' })]));
      apps.data.forEach(function (app) {
        var current = app.slug === here;
        menu.appendChild(el('a', {
          class: 'shb-item' + (current ? ' is-current' : ''), role: 'menuitem', href: app.path,
          'aria-current': current ? 'page' : 'false',
        }, [
          app.icon ? el('img', { src: app.icon, alt: '' }) : el('span', { class: 'shb-dot', 'aria-hidden': 'true' }),
          el('span', { text: app.name }),
        ]));
      });
    }).catch(function () {});
  }
  window.StudioHubBar = { show: start, hide: hide, close: closeBox, ready: ready };
  if (onHub) return;  // its own pages say when
  var begin = function () { start(); settle(); };
  if (document.body) begin(); else document.addEventListener('DOMContentLoaded', begin);
})();
