/*
 * The StudioHub bar: a slim strip at the top of every Studio app, with the app switcher,
 * who's signed in, and Sign out. An app includes it with
 *     <script src="/_hub/bar.js" defer></script>
 * It needs nothing from the app: it brings its own styles (/_hub/bar.css) and follows
 * the page's data-theme="light|dark".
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

  var css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = '/_hub/bar.css';
  document.head.appendChild(css);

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
  var who = el('a', { class: 'shb-link', href: '/me' });
  var out = el('button', { type: 'button', class: 'shb-link', text: 'Sign out' });
  var bar = el('div', { id: 'studiohub-bar', class: 'shb', role: 'navigation', 'aria-label': 'Studio Apps' }, [
    el('div', { class: 'shb-left' }, [switcher, menu]),
    el('div', { class: 'shb-right' }, [who, out]),
  ]);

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

  function measure() {
    document.documentElement.style.setProperty('--studiohub-bar', bar.getBoundingClientRect().height + 'px');
  }

  function start() {
    document.body.insertBefore(bar, document.body.firstChild);
    document.documentElement.classList.add('studiohub');
    measure();
    if (window.ResizeObserver) new ResizeObserver(measure).observe(bar);
    json('/_hub/session').then(function (s) {
      if (!s || !s.user) return;
      csrf = s.csrf_token;
      who.textContent = (s.user.name || s.user.email) + ' · ' + s.account.display_name;
      return json('/_hub/me/apps');
    }).then(function (apps) {
      if (!apps) return;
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
  if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
})();
