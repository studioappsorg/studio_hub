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

  /** Each app's icon: the same drawings as StudioHub's own screens (web/src/icons.tsx). */
  var APP_ICONS = {
    mail: '<path d="M4 10v4a1 1 0 0 0 1 1h3l9 4.5v-15L8 9H5a1 1 0 0 0-1 1Z" /><path d="M8 15l1.2 5h2.6l-1-3.7" /><path d="M20 10v4" />',
    ledger: '<path d="M6 3h12a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H6a1.5 1.5 0 0 1-1.5-1.5v-15A1.5 1.5 0 0 1 6 3Z" /><path d="M8.5 3v18" /><path d="M11.5 8H16M11.5 12H16M11.5 16h2.5" />',
    forms: '<rect x="5" y="4.5" width="14" height="17" rx="1.5" /><path d="M9 3h6v3H9z" /><path d="m8 11 1.2 1.2L11.5 10M8 16.5l1.2 1.2 2.3-2.2M14 11.5h2.5M14 17h2.5" />',
    bookings: '<path d="M20 10V6a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h5.5" /><path d="M4 9.5h16M8 3v3.5M16 3v3.5" /><circle cx="16.5" cy="16.5" r="4.5" /><path d="M16.5 14.3v2.4l1.6 1" />',
    timekeeper: '<path d="M20 10V6a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h5.5" /><path d="M4 9.5h16M8 3v3.5M16 3v3.5" /><circle cx="16.5" cy="16.5" r="4.5" /><path d="M16.5 14.3v2.4l1.6 1" />',
    pages: '<rect x="3.5" y="4.5" width="17" height="15" rx="1.5" /><path d="M3.5 8.5h17M6 6.5h.01M8.3 6.5h.01" /><path d="M6.5 11.5h5v5h-5zM14 12h3.5M14 16h3.5" />',
    contact: '<rect x="3.5" y="5" width="17" height="14" rx="1.5" /><circle cx="9" cy="10.5" r="2" /><path d="M5.8 16c.4-1.8 1.6-2.7 3.2-2.7s2.8.9 3.2 2.7M15 10h3M15 14h3" />',
    members: '<path d="m12 5 9.5 4.5L12 14 2.5 9.500Z" /><path d="M6.500 11.500v4.200c1.500 1.500 3.400 2.300 5.500 2.300s4-.8 5.500-2.300v-4.200M21.500 9.500v5.500" />',
    groups: '<circle cx="9" cy="8.500" r="3" /><path d="M3.500 18.500c.5-3.200 2.700-5 5.500-5s5 1.800 5.500 5" /><path d="M15.500 5.800a3 3 0 0 1 0 5.400M17 14c2 .6 3.200 2.200 3.500 4.500" />',
    inbox: '<path d="M3.5 13.5 6 5.5h12l2.5 8V19a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1Z" /><path d="M3.5 13.5H8l1.5 2.5h5l1.5-2.5h4.5" />',
    hub: '<rect x="4" y="4" width="6.500" height="6.500" rx="1.500" /><rect x="13.500" y="4" width="6.500" height="6.500" rx="1.500" /><rect x="4" y="13.500" width="6.500" height="6.500" rx="1.500" /><rect x="13.500" y="13.500" width="6.500" height="6.500" rx="1.500" />',
  };
  /** The Studio Apps mark: nine squares. */
  /** The Studio Apps mark: nine squares in the brand blue, the top-right one orange (bar.css colours them). */
  var LOGO = '<rect x="3" y="3" width="5" height="5" rx="1.2"/><rect x="9.5" y="3" width="5" height="5" rx="1.2"/>'
    + '<rect class="shb-odd" x="16" y="3" width="5" height="5" rx="1.2"/>'
    + '<rect x="3" y="9.5" width="5" height="5" rx="1.2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1.2"/><rect x="16" y="9.5" width="5" height="5" rx="1.2"/>'
    + '<rect x="3" y="16" width="5" height="5" rx="1.2"/><rect x="9.5" y="16" width="5" height="5" rx="1.2"/><rect x="16" y="16" width="5" height="5" rx="1.2"/>';
  /** An app's icon on its coloured square, as on StudioHub's screens. Our own drawings only. */
  function appIcon(markup, fill) {
    var box = el('span', { class: 'shb-app' + (fill ? ' shb-app--logo' : ''), 'aria-hidden': 'true' });
    box.innerHTML = '<svg viewBox="0 0 24 24" fill="' + (fill ? 'currentColor' : 'none') + '" stroke="' + (fill ? 'none' : 'currentColor')
      + '" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' + markup + '</svg>';
    return box;
  }
  var here = location.pathname.split('/')[1] || '';
  var menu = el('div', { class: 'shb-menu', role: 'menu', hidden: '' });
  var switcher = el('button', { type: 'button', class: 'shb-switch', 'aria-haspopup': 'true', 'aria-expanded': 'false' }, [
    el('span', { class: 'shb-brand', text: 'Studio Apps' }),
  ]);
  // The switcher shows the Studio Apps mark too.
  var mark = el('span', { class: 'shb-mark', 'aria-hidden': 'true' });
  mark.innerHTML = '<svg viewBox="0 0 24 24">' + LOGO + '</svg>';
  switcher.insertBefore(mark, switcher.firstChild);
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
  // On a demo account (README "Demo accounts"): "Demo · resets daily at 2:00", from the Demo module.
  var notice = el('span', { class: 'shb-demo', hidden: '' });
  var bar = el('div', { id: 'studiohub-bar', class: 'shb', role: 'navigation', 'aria-label': 'Studio Apps' }, [
    el('div', { class: 'shb-left' }, [switcher, menu, finder, notice]),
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
    // In the page's own pixels (offsetHeight), not the screen's: an app scaled to fit its window
    // (Fit to screen) scales the bar with it, and takes this off its own height.
    document.documentElement.style.setProperty('--studiohub-bar', bar.offsetHeight + 'px');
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
      if (s.account.demo_notice) {
        notice.textContent = s.account.demo_notice;
        notice.removeAttribute('hidden');
      }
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
      // StudioHub first, under the Studio Apps mark; then each app with its icon.
      var home = !here || onHub;
      menu.appendChild(el('a', {
        class: 'shb-item shb-item--hub' + (home ? ' is-current' : ''), role: 'menuitem', href: '/', 'aria-current': home ? 'page' : 'false',
      }, [appIcon(LOGO, true), el('span', { text: 'StudioHub' })]));
      apps.data.forEach(function (app) {
        var current = app.slug === here && !onHub;
        var drawn = APP_ICONS[app.slug];
        menu.appendChild(el('a', {
          class: 'shb-item' + (current ? ' is-current' : ''), role: 'menuitem', href: app.path,
          'aria-current': current ? 'page' : 'false',
        }, [
          drawn ? appIcon(drawn) : app.icon ? el('img', { src: app.icon, alt: '' }) : el('span', { class: 'shb-dot', 'aria-hidden': 'true' }),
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
