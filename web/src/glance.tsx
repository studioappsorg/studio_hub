/**
 * "At a glance" in the right panel: a screen showing one thing (a person, say) puts a short
 * summary of it there, above the screen's help. The screen sets it while it's open.
 */

import type { ComponentChildren } from 'preact';
import { useEffect, useState } from 'preact/hooks';

let current: ComponentChildren = null;
const listeners = new Set<() => void>();

function set(next: ComponentChildren): void {
  current = next;
  listeners.forEach((l) => l());
}

/** Show `content` at a glance while the calling screen is open. */
export function useGlanceFor(content: ComponentChildren, deps: unknown[]): void {
  useEffect(() => {
    set(content);
    return () => set(null);
  }, deps);
}

export function useGlance(): ComponentChildren {
  const [, force] = useState(0);
  useEffect(() => {
    const l = () => force((n) => n + 1);
    listeners.add(l);
    return () => {
      listeners.delete(l);
    };
  }, []);
  return current;
}
