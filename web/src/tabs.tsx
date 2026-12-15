/**
 * A screen's parts, one at a time, so nothing has to be scrolled to. Each tab has its own
 * address, so links, reloads and the back button work. A tab that's been opened stays as it was
 * left, half-typed forms included, while its screen is open.
 */

import type { ComponentChildren } from 'preact';
import { useEffect, useRef } from 'preact/hooks';
import { Link, useAddress } from './router';

export type Tab = [href: string, label: string, render: () => ComponentChildren];

export function Tabs({ label, tabs }: { label: string; tabs: Tab[] }) {
  const address = useAddress();
  const path = address.split('?')[0];
  // A page inside a tab (/people/teams/<id>) stays in that tab: the longest tab address it starts with.
  const inside = tabs.filter(([href]) => path.startsWith(`${href}/`)).sort((a, b) => b[0].length - a[0].length)[0];
  const here = (tabs.find(([href]) => href === address) ?? tabs.find(([href]) => href === path) ?? inside ?? tabs[0]!)[0];
  const opened = useRef(new Set<string>());
  opened.current.add(here);
  // Two tabs can have a field with the same label, so the same id. Each label is around its own
  // field: without `for`, it belongs to that one and never to a hidden tab's.
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const own = () => box.current?.querySelectorAll('label[for]').forEach((l) => l.querySelector('input, select, textarea') && l.removeAttribute('for'));
    const watch = new MutationObserver(own);
    own();
    watch.observe(box.current!, { childList: true, subtree: true });
    return () => watch.disconnect();
  }, []);
  return (
    <div class="tabpage" ref={box}>
      <nav class="tabs" aria-label={label}>
        {tabs.map(([href, name]) => (
          <Link key={href} href={href} class={`tab${href === here ? ' is-active' : ''}`} {...(href === here ? { 'aria-current': 'page' as const } : {})}>
            {name}
          </Link>
        ))}
      </nav>
      {tabs.map(([href, , render]) => opened.current.has(href) && (
        <div key={href} class="tabpage__page" hidden={href !== here}>{render()}</div>
      ))}
    </div>
  );
}
