import { useState } from 'preact/hooks';
import { api } from '../api';
import { Link } from '../router';
import { Button, describe, formatDate, Loading, Notice, PageHeader, useLoad } from '../ui';
import { SupportAccess } from './Users';

type Mode = 'notify' | 'auto';

interface UpdatesView {
  hub: Mode;
  apps: { slug: string; name: string; version: string; latest: string | null; update_available: boolean; updates: Mode }[];
  window: { any: true } | { any: false; start: number; end: number; zone: string };
}

interface SettingsView {
  mail: { host: string; mail_from: string };
  backups: { every_hours: number; keep: number; command: string };
}

interface DomainView {
  domain: string;
  address: string;
  previous: string | null;
  redirect_until: string | null;
}

const hour = (h: number) => `${String(h).padStart(2, '0')}:00`;

function windowWords(w: UpdatesView['window']) {
  return w.any ? 'at any time' : `between ${hour(w.start)} and ${hour(w.end)} (${w.zone.replace(/_/g, ' ')})`;
}

/** Server: the self-hosted server's settings in one place, each opening its own screen. */
export function ServerOverview() {
  const [loaded] = useLoad(() =>
    Promise.all([
      api<SettingsView>('/server/settings'),
      api<DomainView>('/server/domain'),
      api<UpdatesView>('/server/updates'),
    ]),
  );
  return (
    <>
      <PageHeader title="Server" intro="How this server runs StudioHub and your apps. Only owners can change these." />
      <Loading result={loaded}>
        {() => {
          if (loaded.state !== 'ready') return null;
          const [settings, domain, updates] = loaded.data;
          const auto = updates.apps.filter((a) => a.updates === 'auto').length;
          const ready = updates.apps.filter((a) => a.update_available).length;
          return (
            <div class="server-overview">
              <section class="card">
                <h2 class="card__title"><Link href="/server/domain">Domain</Link></h2>
                <p>{domain.domain || domain.address}</p>
                {domain.previous && domain.redirect_until && (
                  <p class="muted small">{domain.previous} sends people here until {formatDate(domain.redirect_until)}.</p>
                )}
              </section>
              <section class="card">
                <h2 class="card__title"><Link href="/server/email">Email</Link></h2>
                <p>{settings.mail.host ? `Sent through ${settings.mail.host}` : 'Not set up: invites and resets are kept on the server instead of sent.'}</p>
                {settings.mail.host && <p class="muted small">From {settings.mail.mail_from}</p>}
              </section>
              <section class="card">
                <h2 class="card__title"><Link href="/backups">Backups</Link></h2>
                <p>
                  {settings.backups.every_hours ? `Every ${settings.backups.every_hours === 24 ? 'day' : `${settings.backups.every_hours} hours`}, keeping ${settings.backups.keep}` : 'Scheduled backups are off'}
                </p>
                <p class="muted small">{settings.backups.command ? 'Copied off the server too.' : 'Kept on this server only.'}</p>
              </section>
              <section class="card">
                <h2 class="card__title"><Link href="/server/updates">Updates</Link></h2>
                <p>
                  StudioHub {updates.hub === 'auto' ? 'updates itself' : 'tells you when there’s an update'}; {auto === 0 ? 'no apps update' : auto === updates.apps.length ? 'every app updates' : `${auto} of ${updates.apps.length} apps update`} automatically.
                </p>
                <p class="muted small">
                  {ready ? `${ready} app update${ready === 1 ? ' is' : 's are'} ready. ` : ''}Automatic updates happen {windowWords(updates.window)}.
                </p>
              </section>
              <section class="card">
                <h2 class="card__title">Support</h2>
                <SupportAccess always />
              </section>
            </div>
          );
        }}
      </Loading>
    </>
  );
}

/** Server > Updates: automatic or notify, for StudioHub and each app, and when. */
export function UpdateSettings() {
  const [loaded, reload] = useLoad(() => api<UpdatesView>('/server/updates'));
  return (
    <>
      <PageHeader
        title="Updates"
        intro="Choose what updates itself. Anything can still be updated by hand on the Apps screen. If an update doesn't start properly, the version before it carries on."
      />
      <Loading result={loaded}>{() => loaded.state === 'ready' && <UpdatesForm current={loaded.data} onSaved={reload} />}</Loading>
    </>
  );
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

      <section class="card form narrow">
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
