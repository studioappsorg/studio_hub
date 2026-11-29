/**
 * Light or dark appearance. The choice lives in a `studio_theme` cookie on the
 * account's address, so every Studio app there shows the same theme. Until someone
 * picks one, the app follows the computer's own setting. index.html applies it
 * before the first paint, so there's no flash.
 */

import { useState } from 'preact/hooks';

export type Theme = 'light' | 'dark';

function saved(): Theme | null {
  const match = /(?:^|;\s*)studio_theme=([^;]*)/.exec(document.cookie);
  const value = match ? decodeURIComponent(match[1]!) : null;
  return value === 'light' || value === 'dark' ? value : null;
}

const system = (): Theme => (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');

export function startTheme(): void {
  document.documentElement.dataset.theme = saved() ?? system();
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (!saved()) document.documentElement.dataset.theme = system();
  });
}

export function useTheme(): [Theme, (theme: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(saved() ?? system());
  const choose = (next: Theme) => {
    document.cookie = `studio_theme=${next}; path=/; max-age=31536000; samesite=lax`;
    document.documentElement.dataset.theme = next;
    setTheme(next);
  };
  return [theme, choose];
}
