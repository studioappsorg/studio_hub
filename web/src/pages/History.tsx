import { useState } from 'preact/hooks';
import { api, type HistoryEntry, type ManagedUser } from '../api';
import { Button, EmptyState, Loading, Notice, PageHeader, Select, useLoad } from '../ui';

/** The kinds of change, in the words the filter shows. */
export const KINDS: Array<[string, string]> = [
  ['', 'Everything'],
  ['sign-in', 'Signing in and out'],
  ['people', 'People'],
  ['access', 'Who can open which app'],
  ['apps', 'Apps'],
  ['backups', 'Backups'],
  ['settings', 'Settings'],
  ['security', 'Security'],
  ['account', 'The account'],
  ['automations', 'Automations'],
];

const day = new Intl.DateTimeFormat(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
const time = new Intl.DateTimeFormat(undefined, { timeStyle: 'short' });

/** Every change made here, newest first, with who made it (design §10.1). */
export function History() {
  const [actor, setActor] = useState('');
  const [kind, setKind] = useState('');
  const [since, setSince] = useState('');
  const [until, setUntil] = useState('');
  const query = new URLSearchParams();
  if (actor) query.set('actor', actor);
  if (kind) query.set('kind', kind);
  if (since) query.set('since', since);
  if (until) query.set('until', nextDay(until));
  const filters = query.toString();

  const [people] = useLoad(() => api<{ data: ManagedUser[] }>('/users'));
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [first] = useLoad(async () => {
    const page = await api<{ data: HistoryEntry[]; next: string | null }>(`/history?${filters}`);
    setEntries(page.data);
    setNext(page.next);
    return page;
  }, [filters]);
  const [more, setMore] = useState<{ busy: boolean; error: string | null }>({ busy: false, error: null });
  const showMore = () => {
    if (!next) return;
    setMore({ busy: true, error: null });
    api<{ data: HistoryEntry[]; next: string | null }>(`/history?${filters}${filters ? '&' : ''}before=${next}`)
      .then((page) => {
        setEntries((shown) => [...shown, ...page.data]);
        setNext(page.next);
        setMore({ busy: false, error: null });
      })
      .catch(() => setMore({ busy: false, error: "Couldn't load more. Try again." }));
  };

  const peopleOptions: Array<[string, string]> = [['', 'Everyone']];
  if (people.state === 'ready') for (const p of people.data.data) peopleOptions.push([p.id, p.name || p.email]);

  return (
    <>
      <PageHeader
        title="History"
        intro="Every change made here, who made it and when. Kept for a year."
        actions={
          <a class="btn" href={`/_hub/history.csv${filters ? `?${filters}` : ''}`} download>
            Download as a spreadsheet
          </a>
        }
      />
      <div class="toolbar history-filters">
        <Select label="Who" value={actor} onValue={setActor} options={peopleOptions} />
        <Select label="What" value={kind} onValue={setKind} options={KINDS} />
        <label class="field" for="history-since">
          <span>From</span>
          <input id="history-since" type="date" value={since} onInput={(e) => setSince(e.currentTarget.value)} />
        </label>
        <label class="field" for="history-until">
          <span>To</span>
          <input id="history-until" type="date" value={until} onInput={(e) => setUntil(e.currentTarget.value)} />
        </label>
      </div>
      <Loading result={first}>
        {() =>
          entries.length === 0 ? (
            <EmptyState title="Nothing here">
              <p class="muted">{filters ? 'Nothing matches these choices. Try fewer of them.' : 'Changes will show here as they happen.'}</p>
            </EmptyState>
          ) : (
            <>
              {groupByDay(entries).map(([label, items]) => (
                <section key={label} class="history-day">
                  <h2>{label}</h2>
                  <ol class="history-list">
                    {items.map((e) => (
                      <li key={e.id} class={`history-entry history-entry--${e.kind}`}>
                        <time dateTime={e.at}>{time.format(new Date(e.at))}</time>
                        <div>
                          <strong>{e.actor.name || 'Someone'}</strong>
                          {e.actor.type === 'support' && <span class="badge badge--accent">Support</span>}
                          {e.actor.type === 'system' && <span class="badge">Automatic</span>}
                          <span class="history-entry__what"> {e.summary}</span>
                          {(e.device || e.ip) && (
                            <div class="muted small">{[e.device, e.ip].filter(Boolean).join(' · ')}</div>
                          )}
                        </div>
                      </li>
                    ))}
                  </ol>
                </section>
              ))}
              {more.error && <Notice tone="error">{more.error}</Notice>}
              {next && (
                <div class="more">
                  <Button busy={more.busy} onClick={showMore}>Show more</Button>
                </div>
              )}
            </>
          )
        }
      </Loading>
    </>
  );
}

function groupByDay(entries: HistoryEntry[]): Array<[string, HistoryEntry[]]> {
  const groups: Array<[string, HistoryEntry[]]> = [];
  for (const entry of entries) {
    const label = day.format(new Date(entry.at));
    const last = groups[groups.length - 1];
    if (last && last[0] === label) last[1].push(entry);
    else groups.push([label, [entry]]);
  }
  return groups;
}

/** The day after a yyyy-mm-dd date, so "To" includes the whole of that day. */
function nextDay(date: string): string {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

