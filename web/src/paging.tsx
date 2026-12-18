/**
 * Long lists, a window's worth at a time: back, next, or jump to a page. How many fit is worked
 * out from the window's height, so on a computer there's nothing to scroll.
 */

import type { ComponentChildren, RefObject } from 'preact';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import { api } from './api';
import { toCss, useZoom } from '@studioapps/ui';
import { describe, Notice } from './ui';

/** How many rows about `row` pixels high fit below the top of the box, with `head` for headings. */
function useFit(row: number, head: number): [RefObject<HTMLDivElement | null>, number] {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState(0);
  const scale = useZoom();
  useLayoutEffect(() => {
    const at = box.current!;
    const pane = at.closest<HTMLElement>('.tabpage__page, .content')!;
    const measure = () => {
      if (!at.offsetParent) return; // in a tab that isn't showing
      if (innerWidth <= 760) return setSize(10);
      // The screen's pixels, turned into the app's (they differ when the app is scaled to fit).
      const top = toCss(at.getBoundingClientRect().top) + pane.scrollTop;
      const room = toCss(pane.getBoundingClientRect().bottom) - top - head - 70; // 70: the page buttons
      setSize(Math.max(3, Math.floor(room / row)));
    };
    const watch = new ResizeObserver(measure);
    watch.observe(pane);
    if (at.previousElementSibling) watch.observe(at.previousElementSibling);
    measure();
    return () => watch.disconnect();
  }, [row, head, scale]);
  // Rows can be taller than expected: if they didn't fit after all, show fewer. Something opened
  // in a row (a log, details) is meant to be scrolled to.
  useLayoutEffect(() => {
    const at = box.current!;
    const pane = at.closest<HTMLElement>('.tabpage__page, .content')!;
    const over = pane.scrollHeight - pane.clientHeight;
    if (size <= 3 || over < 2 || innerWidth <= 760 || !at.offsetParent || at.querySelector('details[open], .health')) return;
    setSize(Math.max(3, size - Math.ceil(over / (at.offsetHeight / size))));
  });
  return [box, size];
}

function Pager({ page, pages, total, onPage }: { page: number; pages: number; total: number; onPage: (page: number) => void }) {
  if (pages < 2) return null;
  return (
    <nav class="pager" aria-label="Pages">
      <button type="button" class="btn" disabled={page === 0} onClick={() => onPage(page - 1)}>‹ Back</button>
      <label>
        Page{' '}
        <select value={page} onChange={(e) => onPage(Number(e.currentTarget.value))}>
          {Array.from({ length: pages }, (_, n) => <option key={n} value={n}>{n + 1}</option>)}
        </select>{' '}
        of {pages}
      </label>
      <button type="button" class="btn" disabled={page >= pages - 1} onClick={() => onPage(page + 1)}>Next ›</button>
      <span class="muted small">{total} in all</span>
    </nav>
  );
}

/** A list that's all here already. */
export function Pages<T>({ items, row, head = 38, children }: { items: T[]; row: number; head?: number; children: (shown: T[]) => ComponentChildren }) {
  const [box, size] = useFit(row, head);
  const [page, setPage] = useState(0);
  const pages = Math.max(1, Math.ceil(items.length / (size || 1)));
  const here = Math.min(page, pages - 1);
  return (
    <div ref={box}>
      {size > 0 && children(items.slice(here * size, (here + 1) * size))}
      {size > 0 && <Pager page={here} pages={pages} total={items.length} onPage={setPage} />}
    </div>
  );
}

/** A list the server gives a page at a time: `path` answers limit and offset with data and total. */
export function ServerPages<T>({ path, row, head = 38, again = 0, empty, children }: {
  path: string; row: number; head?: number;
  /** Change it to load again. */
  again?: number;
  empty: ComponentChildren;
  children: (shown: T[]) => ComponentChildren;
}) {
  const [box, size] = useFit(row, head);
  const [at, setAt] = useState({ path, page: 0 });
  const page = at.path === path ? at.page : 0; // a new filter starts at the beginning
  const setPage = useCallback((next: number) => setAt({ path, page: next }), [path]);
  const [got, setGot] = useState<{ data: T[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!size) return;
    let current = true;
    api<{ data: T[]; total: number }>(`${path}${path.includes('?') ? '&' : '?'}limit=${size}&offset=${page * size}`)
      .then((r) => {
        if (!current) return;
        setError(null);
        const last = Math.max(0, Math.ceil(r.total / size) - 1);
        if (page > last) setPage(last);
        else setGot(r);
      })
      .catch((e: unknown) => current && setError(describe(e)));
    return () => {
      current = false;
    };
  }, [path, page, size, again]);
  return (
    <div ref={box}>
      {error && <Notice tone="error">{error}</Notice>}
      {!got ? !error && <p class="muted">Loading…</p> : got.total === 0 ? empty : children(got.data.slice(0, size))}
      {got && <Pager page={page} pages={Math.max(1, Math.ceil(got.total / (size || 1)))} total={got.total} onPage={setPage} />}
    </div>
  );
}
