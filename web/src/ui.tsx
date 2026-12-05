/**
 * Small building blocks shared by every screen. The look and the parts every Studio app shares
 * come from @studioapps/ui and are re-exported here; data loading and form submission, which
 * know about StudioHub's API, live here.
 */

import type { ComponentChildren } from 'preact';
import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { Notice } from '@studioapps/ui';
import { api, ApiError } from './api';

// ---------------------------------------------------------------------------
// Data loading

export type Loaded<T> =
  | { state: 'loading' }
  | { state: 'error'; error: string }
  | { state: 'ready'; data: T };

/**
 * Run `load` on mount (and when `reload` is called); track loading and errors.
 * A reload keeps showing what's there until the fresh data arrives, so forms on the
 * page keep their messages and nothing jumps; new `deps` start from "loading".
 */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[] = []): [Loaded<T>, () => void] {
  const [result, setResult] = useState<Loaded<T>>({ state: 'loading' });
  const [version, setVersion] = useState(0);
  const loadedFor = useRef<unknown[] | null>(null);
  useEffect(() => {
    let current = true;
    const previous = loadedFor.current;
    const sameDeps = previous !== null && previous.length === deps.length && deps.every((d, i) => Object.is(d, previous[i]));
    loadedFor.current = deps;
    if (!sameDeps) setResult({ state: 'loading' });
    load()
      .then((data) => current && setResult({ state: 'ready', data }))
      .catch((error: unknown) => current && setResult({ state: 'error', error: describe(error) }));
    return () => {
      current = false;
    };
  }, [...deps, version]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return [result, reload];
}

/** A list endpoint read a page at a time, with "Show more". `path` has no limit or cursor. */
export function usePaged<T>(path: string, pageSize = 50): {
  items: T[]; state: 'loading' | 'ready' | 'error'; error: string | null;
  hasMore: boolean; loadingMore: boolean; more: () => void; reload: () => void;
} {
  const [items, setItems] = useState<T[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [version, setVersion] = useState(0);
  const url = (after: string | null) =>
    `${path}${path.includes('?') ? '&' : '?'}limit=${pageSize}${after ? `&cursor=${encodeURIComponent(after)}` : ''}`;

  useEffect(() => {
    let current = true;
    setState('loading');
    api<{ data: T[]; next_cursor: string | null }>(url(null))
      .then((page) => {
        if (!current) return;
        setItems(page.data);
        setCursor(page.next_cursor);
        setState('ready');
      })
      .catch((e: unknown) => {
        if (!current) return;
        setError(describe(e));
        setState('error');
      });
    return () => {
      current = false;
    };
  }, [path, version]);

  const more = () => {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    api<{ data: T[]; next_cursor: string | null }>(url(cursor))
      .then((page) => {
        setItems((prev) => [...prev, ...page.data]);
        setCursor(page.next_cursor);
      })
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setLoadingMore(false));
  };
  return { items, state, error, hasMore: Boolean(cursor), loadingMore, more, reload: () => setVersion((v) => v + 1) };
}

/** A problem found before asking the server, worded for the person. */
export class UserError extends Error {}

export function describe(error: unknown): string {
  if (error instanceof ApiError) return error.summary;
  if (error instanceof UserError) return error.message;
  if (error instanceof TypeError) return "Couldn't reach StudioHub. Check your connection and try again.";
  return 'Something went wrong. Please try again.';
}

export function Loading({ result, children }: { result: Loaded<unknown>; children: () => ComponentChildren }) {
  if (result.state === 'loading') return <p class="muted">Loading…</p>;
  if (result.state === 'error') return <Notice tone="error">{result.error}</Notice>;
  return <>{children()}</>;
}

/** Form submission with a busy flag and an error message. */
export function useSubmit(action: () => Promise<void>): {
  busy: boolean;
  error: string | null;
  onSubmit: (event: Event) => void;
} {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const onSubmit = (event: Event) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    action()
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };
  return { busy, error, onSubmit };
}

export {
  Badge, Button, Card, Checkbox, ConfirmDangerous, CopyText, count, EmptyState, Field, formatDate, LockedField,
  Notice, PageHeader, Select, SettingsGate, StatusDot, TextArea, useDebounced,
} from '@studioapps/ui';
