/**
 * What goes in StudioHub's two side panels (design §3.2).
 *   Left: what needs doing: the owner's setup checklist, then items needing attention, then the
 *         person's apps for quick access. The same on every screen.
 *   Right: about what's on screen: the selected thing at a glance, then help.
 */

import { Link } from '@studioapps/ui';
import { api, type AppTile, type Attention, type AttentionItem } from './api';
import { useGlance } from './glance';
import { helpFor } from './help';
import { AppIcon } from './icons';
import type { Loaded } from './ui';

export function NeedsAttention({ attention, apps, onChanged }: { attention: Loaded<Attention>; apps: Loaded<{ data: AppTile[] }>; onChanged?: () => void }) {
  const data = attention.state === 'ready' ? attention.data : null;
  const checklist = data?.checklist ?? [];
  const items = data?.items ?? [];
  const tiles = apps.state === 'ready' ? apps.data.data : [];
  return (
    <>
      {checklist.length > 0 && (
        <section class="panel-section checklist" aria-label="Getting started">
          <h3>Getting started</h3>
          <p class="small muted">{checklist.filter((s) => s.done).length} of {checklist.length} done</p>
          <ol class="checklist__steps">
            {checklist.map((step) => (
              <li key={step.key} class={step.done ? 'is-done' : ''}>
                <span class="checklist__mark" aria-hidden="true">{step.done ? '✓' : ''}</span>
                {step.done ? (
                  <span>
                    {step.label} <span class="sr-only">(done)</span>
                  </span>
                ) : (
                  <Link href={step.href}>{step.label}</Link>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}
      <section class="panel-section" aria-label="Needs attention">
        {checklist.length > 0 && <h3>Right now</h3>}
        {attention.state === 'error' ? (
          <p class="small muted">Couldn't check what needs doing. It'll try again shortly.</p>
        ) : items.length ? (
          <ul class="needs__list">
            {items.map((item) => (
              <li key={item.key} class={`needs__item needs__item--${item.tone}`}>
                <div class="needs__row">
                  {item.app ? (
                    <a href={item.href} class="needs__link">
                      <span class="needs__title">{item.title}</span>
                    </a>
                  ) : (
                    <Link href={item.href} class="needs__link">
                      <span class="needs__title">{item.title}</span>
                    </Link>
                  )}
                  {onChanged && <PutAside item={item} onDone={onChanged} />}
                </div>
                {item.detail && <div class="needs__detail">{item.detail}</div>}
              </li>
            ))}
          </ul>
        ) : (
          data && <p class="needs__clear">Nothing needs you right now.</p>
        )}
      </section>
      {tiles.length > 0 && (
        <section class="panel-section" aria-label="Your apps">
          <h3>Your apps</h3>
          <ul class="panel-apps">
            {tiles.map((app) => (
              <li key={app.slug}>
                <a href={app.path}>
                  <AppIcon slug={app.slug} name={app.name} icon={app.icon} size="small" />
                  {app.name}
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

/** Put an item aside for a day; it comes back sooner if there are more of it. */
function PutAside({ item, onDone }: { item: AttentionItem; onDone: () => void }) {
  return (
    <button
      type="button"
      class="needs__aside"
      title="Put aside for a day"
      aria-label={`Put "${item.title}" aside for a day`}
      onClick={() => void api(`/me/attention/${encodeURIComponent(item.key)}/dismiss`, 'POST', { count: item.count ?? 0 }).then(onDone)}
    >
      ×
    </button>
  );
}

export function AboutThisScreen({ path }: { path: string }) {
  const glance = useGlance();
  const help = helpFor(path);
  return (
    <>
      {glance && <section class="panel-section glance" aria-label="At a glance">{glance}</section>}
      <section class="panel-section help" aria-label="Help">
        <h3>{help.title}</h3>
        {help.body}
      </section>
    </>
  );
}

/** How many attention items point at each section, for the toolbar's counts. */
export function countsBySection(attention: Loaded<Attention>): Record<string, number> {
  const counts: Record<string, number> = {};
  if (attention.state !== 'ready') return counts;
  for (const item of attention.data.items) counts[item.href] = (counts[item.href] ?? 0) + 1;
  return counts;
}
