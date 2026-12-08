/** The person's own look. The work is in /_hub/look.js, which apps load too (inside the bar). */

import { useEffect, useState } from 'preact/hooks';
import { api } from './api';

export type Mode = 'light' | 'dark';

export interface Look {
  mode: Mode | 'system';
  light: string;
  dark: string;
  /** Six hex digits, or "app": each app's own colour. */
  accent: string;
  buttons: 'left' | 'right';
}

interface Background {
  name: string;
  bg: string;
  surface: string;
  border: string;
  text: string;
}

export interface StudioLook {
  STANDARD: Look;
  BACKGROUNDS: Record<Mode, Record<string, Background>>;
  ACCENTS: Array<[hex: string, name: string]>;
  tokens: (look: Look, mode: Mode) => Record<string, string>;
  set: (look: Look | null) => void;
  sync: (look: Look | null) => void;
  current: () => Look | null;
}

declare global {
  interface Window {
    StudioLook?: StudioLook;
  }
}

export const look = (): StudioLook | undefined => window.StudioLook;

/** The look in use, or null for the standard one; follows changes made anywhere. */
export function useLook(): Look | null {
  const [, force] = useState(0);
  useEffect(() => {
    const changed = () => force((n) => n + 1);
    window.addEventListener('studiolook', changed);
    return () => window.removeEventListener('studiolook', changed);
  }, []);
  return look()?.current() ?? null;
}

export const saveLook = (next: Look | null): Promise<unknown> =>
  next ? api('/me/look', 'PUT', next) : api('/me/look', 'DELETE');
