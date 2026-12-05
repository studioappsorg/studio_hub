// Builds the web app into dist/, which the StudioHub server serves.
//   node scripts/build.mjs           production build (minified)
//   node scripts/build.mjs --watch   rebuild on change; run `studiohub serve` alongside
import { build, context } from 'esbuild';
import { watch as watchFile } from 'node:fs';
import { copyFile, mkdir } from 'node:fs/promises';

const watch = process.argv.includes('--watch');
const options = {
  entryPoints: ['src/main.tsx'],
  bundle: true,
  format: 'esm',
  target: 'es2022',
  outfile: 'dist/app.js',
  jsx: 'automatic',
  jsxImportSource: 'preact',
  sourcemap: true,
  minify: !watch,
  logLevel: 'info',
};

// The shared look (@studioapps/ui) loads first, then the hub's own styles on top of it.
const STATIC = [
  ['index.html', 'dist/index.html'],
  ['node_modules/@studioapps/ui/src/ui.css', 'dist/ui.css'],
  ['src/styles.css', 'dist/styles.css'],
];

await mkdir('dist', { recursive: true });
for (const [from, to] of STATIC) await copyFile(from, to);
if (watch) {
  await (await context(options)).watch();
  // Started by `studiohub serve --dev`: stop when the server goes away, even if it was
  // killed (the Stop button in VS Code) and couldn't stop us itself.
  if (process.env.STUDIOHUB_DEV_PARENT) {
    process.stdin.on('close', () => process.exit(0));
    process.stdin.on('end', () => process.exit(0));
    process.stdin.resume();
  }
  // esbuild only watches the code, so copy the page and styles again whenever they change.
  for (const [from, to] of STATIC) {
    watchFile(from, () => copyFile(from, to).then(() => console.log(`[watch] copied ${from}`)).catch(() => {}));
  }
} else {
  await build(options);
}
