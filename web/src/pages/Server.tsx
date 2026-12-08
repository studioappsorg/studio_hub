import { useState } from 'preact/hooks';
import { api } from '../api';
import { Button, describe, Loading, Notice, useLoad } from '../ui';

type Mode = 'notify' | 'auto';

interface UpdatesView {
  hub: Mode;
  apps: { slug: string; name: string; version: string; latest: string | null; update_available: boolean; updates: Mode }[];
  window: { any: true } | { any: false; start: number; end: number; zone: string };
}

const hour = (h: number) => `${String(h).padStart(2, '0')}:00`;

/** Settings > Updates: automatic or notify, for StudioHub and each app, and when. */
export function UpdateSettings() {
  const [loaded, reload] = useLoad(() => api<UpdatesView>('/server/updates'));
  return <Loading result={loaded}>{() => loaded.state === 'ready' && <UpdatesForm current={loaded.data} onSaved={reload} />}</Loading>;
}

function UpdatesForm({ current, onSaved }: { current: UpdatesView; onSaved: () => void }) {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [start, setStart] = useState(current.window.any ? 1 : current.window.start);
  const [end, setEnd] = useState(current.window.any ? 5 : current.window.end);
  const [busy, setBusy] = useState(false);

  async function save(body: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await api('/server/updates', 'PUT', body);
      setSaved(true);
      onSaved();
    } catch (e) {
      setError(describe(e));
    } finally {
      setBusy(false);
    }
  }

  const choice = (name: string, value: Mode, onChange: (m: Mode) => void) => (
    <span class="update-choice">
      <label class="small"><input type="radio" name={name} checked={value === 'notify'} disabled={busy} onChange={() => onChange('notify')} /> Tell me</label>
      <label class="small"><input type="radio" name={name} checked={value === 'auto'} disabled={busy} onChange={() => onChange('auto')} /> Automatically</label>
    </span>
  );
  const hours = Array.from({ length: 24 }, (_, h) => h);

  return (
    <>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <section class="card">
        <table class="table table--plain">
          <thead>
            <tr><th>What</th><th>Version</th><th>When there’s a new version</th></tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>StudioHub</strong></td>
              <td class="muted small">See the Apps screen</td>
              <td>{choice('hub', current.hub, (hub) => void save({ hub }))}</td>
            </tr>
            {current.apps.map((a) => (
              <tr key={a.slug}>
                <td><strong>{a.name}</strong></td>
                <td class="small">{a.version}{a.update_available && a.latest ? <span class="muted"> · {a.latest} ready</span> : ''}</td>
                <td>{choice(`app-${a.slug}`, a.updates, (mode) => void save({ apps: { [a.slug]: mode } }))}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!current.apps.length && <p class="muted small">No apps are installed yet.</p>}
      </section>

      <section class="card form">
        <h2 class="card__title">When automatic updates happen</h2>
        <p class="muted small">Updates take a minute or so and apps keep working while they happen, but a quiet time is safest.</p>
        <label class="small">
          <input type="radio" name="window" checked={current.window.any} disabled={busy} onChange={() => void save({ window: { any: true } })} /> At any time
        </label>
        <label class="small">
          <input type="radio" name="window" checked={!current.window.any} disabled={busy}
                 onChange={() => void save({ window: { any: false, start, end, zone } })} /> Only between
          {' '}
          <select value={start} disabled={busy} onChange={(e) => setStart(Number(e.currentTarget.value))}>
            {hours.map((h) => <option key={h} value={h}>{hour(h)}</option>)}
          </select>
          {' and '}
          <select value={end} disabled={busy} onChange={(e) => setEnd(Number(e.currentTarget.value))}>
            {hours.map((h) => <option key={h} value={h}>{hour(h)}</option>)}
          </select>
          {' '}<span class="muted">({zone.replace(/_/g, ' ')})</span>
        </label>
        {!current.window.any && (current.window.start !== start || current.window.end !== end || current.window.zone !== zone) && (
          <div><Button variant="primary" busy={busy} onClick={() => void save({ window: { any: false, start, end, zone } })}>Save the times</Button></div>
        )}
      </section>
    </>
  );
}
