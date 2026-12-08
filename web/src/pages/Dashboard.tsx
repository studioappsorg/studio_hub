import { useState } from 'preact/hooks';
import { api, type ActivityItem, type HomeTile, type HomeView } from '../api';
import { AppIcon } from '../icons';
import { Pages } from '../paging';
import { Link } from '../router';
import { useSession } from '../session';
import { Tabs } from '../tabs';
import { EmptyState, Loading, PageHeader, useLoad } from '../ui';

const number = new Intl.NumberFormat();

function shown(f: HomeTile['figures'][number]): string {
  if (f.text) return f.text;
  if (f.value === null) return '—';
  return f.format === 'percent' ? `${number.format(f.value)}%` : number.format(f.value);
}

const when = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });

/** Home (design §7): each app with its figures, and what's happened lately. Needs attention is
 * in the left panel, as on every screen. Figures and activity come from the apps, filtered to
 * what this person may see. */
export function Dashboard() {
  const { session } = useSession();
  const [home, reload] = useLoad(() => api<HomeView>('/me/home'));
  const admin = session.user.role === 'owner' || session.user.role === 'admin';
  const first = (session.user.name || session.user.email).split(/[\s@]/)[0];

  return (
    <>
      <PageHeader title={`Hello, ${first}`} />
      <Loading result={home}>
        {() => {
          if (home.state !== 'ready') return null;
          const { tiles, activity } = home.data;
          if (!tiles.length)
            return (
              <EmptyState
                title="No apps yet"
                action={admin && (
                  <Link href="/apps" class="btn btn--primary">
                    Add your first app
                  </Link>
                )}
              >
                <p class="muted">
                  {admin
                    ? 'Apps you add for your team will appear here.'
                    : "Your account owner hasn't given you any apps yet. Ask them to add you."}
                </p>
              </EmptyState>
            );
          return (
            <Tabs label="Home" tabs={[
              ['/', 'Your apps', () => (
                <ul class="app-grid">
                  {tiles.map((tile) => (
                    <li key={tile.slug}>
                      <Tile tile={tile} onChanged={reload} />
                    </li>
                  ))}
                </ul>
              )],
              ['/?tab=activity', 'Recent activity', () => <Activity items={activity} />],
            ]} />
          );
        }}
      </Loading>
    </>
  );
}

function Tile({ tile, onChanged }: { tile: HomeTile; onChanged: () => void }) {
  const [choosing, setChoosing] = useState(false);
  const [picked, setPicked] = useState<string[]>(tile.chosen);
  const toggle = (id: string) =>
    setPicked(picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id].slice(-2));
  const save = () =>
    void api(`/me/home/tiles/${tile.slug}`, 'PUT', { stats: picked }).then(() => {
      setChoosing(false);
      onChanged();
    });

  return (
    <div class="app-tile card">
      <a class="app-tile__head" href={tile.path}>
        <AppIcon slug={tile.slug} name={tile.name} icon={tile.icon} size="large" />
        <span>
          <span class="app-tile__name">{tile.name}</span>
          <span class="muted small app-tile__role">{tile.role}</span>
        </span>
      </a>
      {tile.figures.length > 0 && (
        <dl class="app-tile__figures">
          {tile.figures.map((f) => (
            <a key={f.id} class="figure" href={f.link}>
              <dt class="small muted">{f.label}</dt>
              <dd>{shown(f)}</dd>
            </a>
          ))}
        </dl>
      )}
      {tile.unavailable && <p class="small muted">Figures will be back when {tile.name} answers again.</p>}
      {tile.available.length > 1 && !choosing && (
        <button type="button" class="btn btn--link small app-tile__choose" onClick={() => { setPicked(tile.chosen); setChoosing(true); }}>
          Choose figures
        </button>
      )}
      {choosing && (
        <fieldset class="app-tile__picker">
          <legend class="small">Show up to two</legend>
          {tile.available.map((s) => (
            <label key={s.id} class="small">
              <input type="checkbox" checked={picked.includes(s.id)} onChange={() => toggle(s.id)} /> {s.label}
            </label>
          ))}
          <div class="row-actions row-actions--left">
            <button type="button" class="btn btn--primary small" onClick={save}>Save</button>
            <button type="button" class="btn btn--plain small" onClick={() => setChoosing(false)}>Cancel</button>
          </div>
        </fieldset>
      )}
    </div>
  );
}

function Activity({ items }: { items: ActivityItem[] }) {
  return (
    <section class="card activity">
      <h2 class="card__title">Recent activity</h2>
      {items.length ? (
        <Pages items={items} row={42} head={20}>
          {(shown) => (
            <ul class="activity__list">
              {shown.map((item, i) => (
                <li key={i}>
                  <a href={item.link}>{item.text}</a>
                  <span class="small muted">
                    {item.app_name} · {when.format(new Date(item.at))}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Pages>
      ) : (
        <p class="muted small">Nothing yet. Paid invoices, new bookings, form answers and the like show here as they happen.</p>
      )}
    </section>
  );
}
