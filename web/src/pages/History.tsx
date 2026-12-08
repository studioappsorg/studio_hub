import { useState } from 'preact/hooks';
import { api, type HistoryEntry, type ManagedUser } from '../api';
import { ServerPages } from '../paging';
import { EmptyState, Select, useLoad } from '../ui';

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

const day = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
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
  const peopleOptions: Array<[string, string]> = [['', 'Everyone']];
  if (people.state === 'ready') for (const p of people.data.data) peopleOptions.push([p.id, p.name || p.email]);

  return (
    <>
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
        <a class="btn" href={`/_hub/history.csv${filters ? `?${filters}` : ''}`} download>Download</a>
      </div>
      <ServerPages<HistoryEntry>
        path={`/history${filters ? `?${filters}` : ''}`}
        row={60}
        head={4}
        empty={
          <EmptyState title="Nothing here">
            <p class="muted">{filters ? 'Nothing matches these choices. Try fewer of them.' : 'Changes will show here as they happen.'}</p>
          </EmptyState>
        }
      >
        {(shown) => (
          <ol class="history-list">
            {shown.map((e) => (
              <li key={e.id} class={`history-entry history-entry--${e.kind}`}>
                <time dateTime={e.at}>{day.format(new Date(e.at))}<br />{time.format(new Date(e.at))}</time>
                <div>
                  <strong>{e.actor.name || 'Someone'}</strong>
                  {e.actor.type === 'support' && <span class="badge badge--accent">Support</span>}
                  {e.actor.type === 'system' && <span class="badge">Automatic</span>}
                  <span class="history-entry__what"> {e.summary}</span>
                  {(e.device || e.ip) && <div class="muted small">{[e.device, e.ip].filter(Boolean).join(' · ')}</div>}
                </div>
              </li>
            ))}
          </ol>
        )}
      </ServerPages>
    </>
  );
}

/** The day after a yyyy-mm-dd date, so "To" includes the whole of that day. */
function nextDay(date: string): string {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

