import { Fragment } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { api, type App, type CatalogList, type HubStatus, type InstallJob, type SessionInfo } from '../api';
import { AppIcon } from '../icons';
import { Modal } from '../modal';
import { Pages } from '../paging';
import { usePath } from '../router';
import { useSession } from '../session';
import { Tabs, type Tab } from '../tabs';
import { Button, describe, EmptyState, formatDate, Loading, Notice, PageHeader, StatusDot, useLoad } from '../ui';

/** Apps: the ones in use, and for a self-hosted owner, adding and updating them. */
export function Apps() {
  const { session } = useSession();
  const owner = session.user.role === 'owner' && session.mode !== 'hosted';
  const tabs: Tab[] = [['/apps', 'Your apps', () => <YourApps />]];
  if (owner)
    tabs.push(
      ['/apps/add', 'Add or update', () => <ServerApps part="catalog" />],
      ['/apps/changes', 'Recent changes', () => <ServerApps part="changes" />],
    );
  return (
    <>
      <PageHeader title="Apps" />
      <Tabs label="Apps" tabs={tabs} />
    </>
  );
}

/** Whether each app is running, and keeping up with changes made here. */
function YourApps() {
  const [apps, reload] = useLoad(() => api<{ data: App[] }>('/apps'));
  const [health, reloadHealth] = useLoad(() => api<{ data: AppHealth[]; logs: boolean }>('/server/health'));
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const timer = setInterval(() => {
      reload();
      reloadHealth();
    }, 30_000);
    return () => clearInterval(timer);
  }, []);
  const healthOf = (slug: string) => (health.state === 'ready' ? health.data.data.find((h) => h.slug === slug) : undefined);
  const [message, setMessage] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);

  const resync = (app: App) =>
    api(`/apps/${app.slug}/resync`, 'POST')
      .then(() => {
        setMessage({ tone: 'success', text: `${app.name} will fetch everyone again in a moment.` });
        reload();
      })
      .catch((e: unknown) => setMessage({ tone: 'error', text: describe(e) }));

  return (
    <>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <Loading result={apps}>
        {() =>
          apps.state === 'ready' && apps.data.data.length ? (
            <Pages items={apps.data.data} row={62}>{(shown) => (
            <table class="table">
              <thead>
                <tr>
                  <th>App</th>
                  <th>Running</th>
                  <th>Version</th>
                  <th>Keeping up</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {shown.map((app) => {
                  const h = healthOf(app.slug);
                  return (<Fragment key={app.slug}>
                  <tr>
                    <td>
                      <span class="with-icon"><AppIcon slug={app.slug} name={app.name} icon={app.icon} /><strong>{app.name}</strong></span>
                    </td>
                    <td class="small">
                      {h ? <StatusDot status={DOT[h.status] ?? 'off'} label={h.status_name} /> : <span class="muted">—</span>}
                      {h?.uptime_7_days != null && <div class="muted">{h.uptime_7_days}% this week</div>}
                    </td>
                    <td class="small">{app.version || '—'}</td>
                    <td class="small">
                      {app.sync?.failed ? (
                        <span class="field__error">
                          Couldn't reach it. {app.sync.last_error}
                        </span>
                      ) : app.sync?.waiting ? (
                        <span>
                          {app.sync.waiting} change{app.sync.waiting === 1 ? '' : 's'} waiting
                          {app.sync.last_error && <span class="muted"> · last try: {app.sync.last_error}</span>}
                        </span>
                      ) : (
                        <span>Up to date</span>
                      )}
                      <div class="muted">Last heard from {formatDate(app.sync?.last_heard_at ?? null)}</div>
                    </td>
                    <td class="table__actions">
                      <Button onClick={() => setOpen(open === app.slug ? null : app.slug)}>
                        {open === app.slug ? 'Hide details' : 'Details'}
                      </Button>
                      <Button onClick={() => void resync(app)}>Resync now</Button>
                    </td>
                  </tr>
                  {open === app.slug && h && (
                    <tr>
                      <td colSpan={5}><HealthDetails health={h} logs={health.state === 'ready' && health.data.logs} /></td>
                    </tr>
                  )}
                  </Fragment>);
                })}
              </tbody>
            </table>
            )}</Pages>
          ) : (
            <EmptyState title="No apps yet">
              <p class="muted">Apps added to this server will appear here.</p>
            </EmptyState>
          )
        }
      </Loading>
    </>
  );
}

interface AppHealth {
  slug: string;
  name: string;
  version: string;
  status: 'unknown' | 'running' | 'not_responding' | 'updating' | 'stopped';
  status_name: string;
  checked_at: string | null;
  down_since: string | null;
  last_error: string;
  checks: Array<{ id: string; status: string; detail: string }>;
  container: { state?: string; restarts?: number; memory_mb?: number; cpu_percent?: number };
  uptime_7_days: number | null;
  has_logs: boolean;
  problems: Array<{ account: string; type: string; at: string }>;
}

const DOT: Record<string, 'ok' | 'warning' | 'down' | 'busy' | 'off'> = {
  running: 'ok', not_responding: 'down', stopped: 'down', updating: 'busy', unknown: 'off',
};
const CHECK_DOT: Record<string, 'ok' | 'warning' | 'down'> = { ok: 'ok', warning: 'warning', error: 'down' };
const PROBLEMS: Record<string, string> = { migration_failed: "Couldn't upgrade its data" };

function HealthDetails({ health, logs }: { health: AppHealth; logs: boolean }) {
  const { session } = useSession();
  const [log, setLog] = useState<{ lines: string[] } | { error: string } | null>(null);
  const showLog = () =>
    api<{ lines: string[] }>(`/server/apps/${health.slug}/logs`)
      .then(setLog)
      .catch((e: unknown) => setLog({ error: describe(e) }));
  const c = health.container;
  return (
    <div class="health">
      {health.down_since && health.status !== 'running' && (
        <Notice tone="error">Not answering since {formatDate(health.down_since)}. {health.last_error}</Notice>
      )}
      <dl class="health__facts">
        <div><dt>Last checked</dt><dd>{formatDate(health.checked_at)}</dd></div>
        {c.state && <div><dt>Container</dt><dd>{c.state}{c.restarts ? `, restarted ${c.restarts} times` : ''}</dd></div>}
        {c.memory_mb != null && <div><dt>Memory</dt><dd>{c.memory_mb} MB</dd></div>}
        {c.cpu_percent != null && <div><dt>CPU</dt><dd>{c.cpu_percent}%</dd></div>}
        {health.last_error && health.status === 'running' && <div><dt>Last error</dt><dd>{health.last_error}</dd></div>}
      </dl>
      {health.checks.length > 0 && (
        <ul class="plain-list">
          {health.checks.map((check) => (
            <li key={check.id}><StatusDot status={CHECK_DOT[check.status] ?? 'warning'} label={check.detail || check.id} /></li>
          ))}
        </ul>
      )}
      {health.problems.map((p) => (
        <Notice key={`${p.account}-${p.type}`} tone="warning">
          {p.account}: {PROBLEMS[p.type] ?? p.type.replace(/_/g, ' ')} ({formatDate(p.at)})
        </Notice>
      ))}
      {logs && health.has_logs && session.user.role === 'owner' && (
        <div class="row-actions row-actions--left">
          <Button onClick={showLog}>Show its log</Button>
          <a class="btn btn--link" href={`/_hub/server/apps/${health.slug}/logs?download=true`}>Download the log</a>
        </div>
      )}
      {log && 'error' in log && <Notice tone="error">{log.error}</Notice>}
      {log && 'lines' in log && (
        <pre class="job__log health__log" tabIndex={0} aria-label={`${health.name}'s log`}>
          {log.lines.join('\n') || 'Nothing in the log yet.'}
        </pre>
      )}
    </div>
  );
}

const JOB_NAMES = { install_app: 'Install', update_app: 'Update', remove_app: 'Remove', update_hub: 'Update StudioHub', reload_routes: 'Reload routes' } as const;

/** Self-hosted owners: install, update and remove apps on this server, and see what happened. */
function ServerApps({ part }: { part: 'catalog' | 'changes' }) {
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  const [data, reload] = useLoad(async () => {
    const info = await api<SessionInfo>('/session');
    if (!owner || info.mode !== 'self-hosted') return null;
    return Promise.all([
      api<CatalogList>('/server/catalog'), api<{ data: InstallJob[] }>('/server/installs'), api<HubStatus>('/server/hub'),
    ]);
  });
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [showing, setShowing] = useState<string | null>(null);
  const working = data.state === 'ready' && (data.data?.[1].data.some((j) => j.status === 'pending' || j.status === 'running') || data.data?.[2].busy);

  // While something is being installed, check every couple of seconds.
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(reload, 2000);
    return () => clearInterval(timer);
  }, [working]);
  // Both tabs stay open behind each other: catch up when this one's shown.
  const path = usePath();
  useEffect(() => reload(), [path]);

  if (data.state !== 'ready' || !data.data) return null;
  const [catalog, installs, hub] = data.data;
  const updateHub = () => {
    if (!confirm(`Update StudioHub to ${hub.latest}? It starts the new version beside this one and switches over once it's working, so apps and sign-ins carry on. This page reloads when it's done.`)) return;
    setError(null);
    api('/server/hub/update', 'POST')
      .then(reload)
      .catch((e: unknown) => setError(describe(e)));
  };
  const ask = (type: InstallJob['type'], slug: string) => {
    setError(null);
    api('/server/installs', 'POST', { type, slug })
      .then(reload)
      .catch((e: unknown) => setError(describe(e)));
  };
  const check = () => {
    setError(null);
    setChecking(true);
    api('/server/catalog/refresh', 'POST')
      .then(reload)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setChecking(false));
  };

  const latest = installs.data[0];
  const shownJob = installs.data.find((job) => job.id === showing);
  if (part === 'changes')
    return installs.data.length ? (
      <section class="card">
        <Pages items={installs.data} row={38} head={30}>{(shown) => <>
        {shown.map((job) => (
          <div key={job.id} class="job-row">
            <span>
              {JOB_NAMES[job.type]} {job.slug} · {formatDate(job.created_at)} ·{' '}
              <span class={job.status === 'failed' ? 'field__error' : ''}>{job.status === 'pending' ? 'waiting' : job.status}</span>
            </span>
            {job.log && <button type="button" class="btn btn--link" onClick={() => setShowing(job.id)}>What happened</button>}
          </div>
        ))}
        </>}</Pages>
        {shownJob && (
          <Modal title={`${JOB_NAMES[shownJob.type]} ${shownJob.slug}`} intro={`${formatDate(shownJob.created_at)} · ${shownJob.status}`} onClose={() => setShowing(null)}>
            <div class="modal__body"><pre class="job__log">{shownJob.log}</pre></div>
          </Modal>
        )}
      </section>
    ) : (
      <EmptyState title="Nothing yet"><p class="muted">Apps you install, update or remove show here.</p></EmptyState>
    );

  return (
    <section class="card">
      {error && <Notice tone="error">{error}</Notice>}
      <div class="hub-version">
        <div>
          <strong>StudioHub {hub.version}</strong>
          <div class="muted small">
            {hub.busy ? `Updating to ${hub.latest}…` : hub.update_available ? `${hub.latest} is ready.${hub.notes ? ` ${hub.notes}` : ''}` : hub.latest ? 'Up to date.' : "The catalog doesn't list a StudioHub version yet."}
          </div>
        </div>
        <span class="row-actions">
          {catalog.refreshable && <Button busy={checking} disabled={working} onClick={check}>Check for new apps and versions</Button>}
          {hub.update_available && !hub.busy && <Button variant="primary" disabled={working} onClick={updateHub}>Update StudioHub</Button>}
        </span>
      </div>
      {catalog.data.length ? (
        <Pages items={catalog.data} row={66} head={16}>{(shown) => (
        <table class="table table--plain">
          <tbody>
            {shown.map((entry) => (
              <tr key={entry.slug}>
                <td>
                  <span class="with-icon">
                    <AppIcon slug={entry.slug} name={entry.name} />
                    <span><strong>{entry.name}</strong><div class="muted small">{entry.description}</div></span>
                  </span>
                </td>
                <td class="small">
                  {entry.installed ? `Installed: ${entry.installed_version}` : 'Not installed'}
                  {entry.retired && <div class="muted">No longer offered</div>}
                  {entry.update_available && <div>{entry.version} is ready</div>}
                </td>
                <td class="table__actions">
                  <span class="row-actions">
                    {!entry.installed && <Button variant="primary" disabled={working} onClick={() => ask('install_app', entry.slug)}>Install</Button>}
                    {entry.update_available && <Button variant="primary" disabled={working} onClick={() => ask('update_app', entry.slug)}>Update</Button>}
                    {entry.installed && (
                      <Button variant="danger" disabled={working}
                              onClick={() => confirm(`Remove ${entry.name}? Its data is kept, in case you install it again.`) && ask('remove_app', entry.slug)}>
                        Remove
                      </Button>
                    )}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        )}</Pages>
      ) : (
        <p class="muted small">{catalog.refreshable ? 'No apps are available yet.' : 'No app catalog is set up on this server.'}</p>
      )}
      {latest && <p class="small muted">Last change: {JOB_NAMES[latest.type]} {latest.slug}, {latest.status === 'pending' ? 'waiting' : latest.status}</p>}
    </section>
  );
}
