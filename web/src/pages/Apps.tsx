import { useEffect, useState } from 'preact/hooks';
import { api, type App, type CatalogList, type HubStatus, type InstallJob, type SessionInfo } from '../api';
import { useSession } from '../session';
import { Button, describe, EmptyState, formatDate, Loading, Notice, PageHeader, useLoad } from '../ui';
import { AccountTabs } from './AccountTabs';

/** The apps this account uses, and whether each is keeping up with changes made here. */
export function Apps() {
  const [apps, reload] = useLoad(() => api<{ data: App[] }>('/apps'));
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
      <AccountTabs />
      <PageHeader title="Apps" intro="The apps your team can use here. Changes to people reach each app within seconds." />
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <Loading result={apps}>
        {() =>
          apps.state === 'ready' && apps.data.data.length ? (
            <table class="table">
              <thead>
                <tr>
                  <th>App</th>
                  <th>Version</th>
                  <th>Keeping up</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {apps.data.data.map((app) => (
                  <tr key={app.slug}>
                    <td>
                      <strong>{app.name}</strong>
                      <div class="muted small">{app.path}</div>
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
                      <Button onClick={() => void resync(app)}>Resync now</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <EmptyState title="No apps yet">
              <p class="muted">Apps added to this server will appear here.</p>
            </EmptyState>
          )
        }
      </Loading>
      <ServerApps onChange={reload} />
    </>
  );
}

const JOB_NAMES = { install_app: 'Install', update_app: 'Update', remove_app: 'Remove', update_hub: 'Update StudioHub', reload_routes: 'Reload routes' } as const;

/** Self-hosted owners: install, update and remove apps on this server, and see what happened. */
function ServerApps({ onChange }: { onChange: () => void }) {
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
  const working = data.state === 'ready' && (data.data?.[1].data.some((j) => j.status === 'pending' || j.status === 'running') || data.data?.[2].busy);

  // While something is being installed, check every couple of seconds.
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => {
      reload();
      onChange();
    }, 2000);
    return () => clearInterval(timer);
  }, [working]);

  if (data.state !== 'ready' || !data.data) return null;
  const [catalog, installs, hub] = data.data;
  const updateHub = () => {
    if (!confirm(`Update StudioHub to ${hub.latest}? It starts the new version beside this one and switches over once it's working, so apps and sign-ins carry on. This page reloads when it's done.`)) return;
    setError(null);
    api('/server/hub/update', 'POST')
      .then(reload)
      .catch((e: unknown) => setError(describe(e)));
  };
  const setUpdates = (updates: HubStatus['updates']) => {
    setError(null);
    api('/server/hub/updates', 'PUT', { updates })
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

  return (
    <section class="card">
      <h2 class="card__title">On this server</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="hub-version">
        <div>
          <strong>StudioHub {hub.version}</strong>
          <div class="muted small">
            {hub.busy ? `Updating to ${hub.latest}…` : hub.update_available ? `${hub.latest} is ready.${hub.notes ? ` ${hub.notes}` : ''}` : hub.latest ? 'Up to date.' : "The catalog doesn't list a StudioHub version yet."}
          </div>
        </div>
        {hub.update_available && !hub.busy && <Button variant="primary" disabled={working} onClick={updateHub}>Update StudioHub</Button>}
      </div>
      <fieldset class="hub-updates">
        <legend class="small">When there's a new StudioHub</legend>
        <label class="small"><input type="radio" name="hub-updates" checked={hub.updates === 'notify'} onChange={() => setUpdates('notify')} /> Tell me, and I'll update it here</label>
        <label class="small"><input type="radio" name="hub-updates" checked={hub.updates === 'auto'} onChange={() => setUpdates('auto')} /> Update it automatically</label>
      </fieldset>
      {catalog.data.length ? (
        <table class="table table--plain">
          <tbody>
            {catalog.data.map((entry) => (
              <tr key={entry.slug}>
                <td>
                  <strong>{entry.name}</strong>
                  <div class="muted small">{entry.description}</div>
                </td>
                <td class="small">
                  {entry.installed ? `Installed: ${entry.installed_version}` : 'Not installed'}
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
      ) : (
        <p class="muted small">{catalog.refreshable ? 'No apps are available yet.' : 'No app catalog is set up on this server.'}</p>
      )}
      {catalog.refreshable && (
        <p>
          <Button variant="plain" busy={checking} disabled={working} onClick={check}>Check for new apps and versions</Button>
        </p>
      )}
      {installs.data.length > 0 && (
        <>
          <h3 class="small muted">Recent changes</h3>
          {installs.data.slice(0, 5).map((job) => (
            <details key={job.id} class="job" open={job.status === 'failed' || job.status === 'running'}>
              <summary>
                {JOB_NAMES[job.type]} {job.slug} · {formatDate(job.created_at)} ·{' '}
                <span class={job.status === 'failed' ? 'field__error' : ''}>{job.status === 'pending' ? 'waiting' : job.status}</span>
              </summary>
              {job.log && <pre class="job__log">{job.log}</pre>}
            </details>
          ))}
        </>
      )}
    </section>
  );
}
