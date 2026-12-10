// The bar draws each app's icon itself (it runs inside every app, without StudioHub's web code):
// its drawings must stay the same as StudioHub's own (src/icons.tsx).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const bar = readFileSync(new URL('../../server/studiohub/static/bar.js', import.meta.url), 'utf8');
const icons = readFileSync(new URL('../src/icons.tsx', import.meta.url), 'utf8');

function entries(text, start, pattern) {
  const from = text.indexOf(start);
  const block = text.slice(from, text.indexOf('};', from));
  return Object.fromEntries([...block.matchAll(pattern)].map((m) => [m[1], m[2]]));
}

test('the bar has every app icon StudioHub draws, drawn the same', () => {
  const ours = entries(icons, 'const ICONS', /\n {2}(\w+): (?:<>)?(.*?)(?:<\/>)?,(?=\n)/g);
  const barred = entries(bar, 'var APP_ICONS', /\n {4}(\w+): '(.*?)',(?=\n)/g);
  delete ours.wait; // not an app
  assert.deepEqual(Object.keys(barred).sort(), Object.keys(ours).sort());
  for (const [slug, drawing] of Object.entries(ours)) assert.equal(barred[slug], drawing, slug);
});

test('the menu starts with StudioHub, and has no All apps', () => {
  assert.match(bar, /text: 'StudioHub'/);
  assert.doesNotMatch(bar, /All apps/);
});
