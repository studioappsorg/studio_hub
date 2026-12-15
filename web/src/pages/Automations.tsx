import { useState } from 'preact/hooks';
import { api, type Automation, type AutomationCatalog } from '../api';
import { Flow, RUN_WORDS, sentence } from '../automation';
import { Pages } from '../paging';
import { Link, navigate } from '../router';
import { AutomationEditor } from './AutomationEditor';
import { Button, describe, EmptyState, formatDate, Loading, Notice, PageHeader, StatusDot, useLoad } from '../ui';

/** Every automation, drawn as its apps joined by arrows with a sentence beside it (design §6). */
export function Automations({ open }: { /** "new", or the one to change, in a box over the list. */ open?: string | undefined }) {
  const [done, setDone] = useState<string | null>(null);
  const [data, reload] = useLoad(() =>
    Promise.all([
      api<{ data: Automation[] }>('/automations'),
      api<AutomationCatalog>('/automations/catalog'),
      api<{ paused: boolean }>('/automations/settings'),
    ]),
  );
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const change = (key: string, action: () => Promise<unknown>) => {
    setBusy(key);
    setError(null);
    action()
      .then(reload)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(null));
  };

  const paused = data.state === 'ready' && data.data[2].paused;
  const some = data.state === 'ready' && data.data[0].data.length > 0;

  return (
    <>
      <PageHeader
        title="Automations"
        actions={
          <>
            {some && (
              <Button busy={busy === 'all'} onClick={() => change('all', () => api('/automations/settings', 'PUT', { paused: !paused }))}>
                {paused ? 'Switch them all back on' : 'Pause them all'}
              </Button>
            )}
            <Link href="/automations/recipes" class="btn">Recipes</Link>
            <Link href="/automations/new" class="btn btn--primary">New automation</Link>
          </>
        }
      />
      {error && <Notice tone="error">{error}</Notice>}
      {done && !open && <Notice tone="success">{done}</Notice>}
      {open && (
        <AutomationEditor
          key={open}
          id={open === 'new' ? undefined : open}
          onClose={(words) => {
            setDone(words ?? null);
            reload();
            navigate('/automations');
          }}
        />
      )}
      <Loading result={data}>
        {() => {
          if (data.state !== 'ready') return null;
          const [list, catalog] = data.data;
          const appsThatTalk = catalog.apps.filter((a) => a.slug !== 'hub' && (a.events.length || a.actions.length));
          return (
            <>
              {paused && (
                <Notice tone="warning">
                  All automations are paused. Nothing new starts, and runs already going wait at their next step.
                </Notice>
              )}
              {list.data.length === 0 ? (
                <EmptyState
                  title="No automations yet"
                  action={
                    <>
                      <Link href="/automations/recipes" class="btn btn--primary">Start from a recipe</Link>{' '}
                      <Link href="/automations/new" class="btn">Make your own</Link>
                    </>
                  }
                >
                  <p class="muted">
                    For example: when someone answers a form in Forms, add them to a list in Campaign.
                  </p>
                  {appsThatTalk.length < 2 && (
                    <p class="muted small">
                      Automations join your apps together, so they need apps that report events or take actions. Add
                      apps under <Link href="/apps">Apps</Link>.
                    </p>
                  )}
                </EmptyState>
              ) : (
                <Pages items={list.data} row={110} head={4}>{(shown) => (
                <ul class="automation-list">
                  {shown.map((a) => (
                    <li key={a.id} class={`automation-row${a.status === 'paused' || paused ? ' is-paused' : ''}`}>
                      <Flow catalog={catalog} automation={a} />
                      <div class="automation-row__words">
                        <Link href={`/automations/${a.id}`} class="automation-row__name">{a.name}</Link>
                        <p>{sentence(catalog, a)}</p>
                        <p class="muted small">
                          {a.last_run
                            ? `Last ran ${formatDate(a.last_run.at)}: ${RUN_WORDS[a.last_run.status] ?? a.last_run.status}`
                            : 'Not run yet'}
                          {a.author && ` · runs with ${a.author}'s app roles`}
                        </p>
                      </div>
                      <div class="automation-row__end">
                        <StatusDot status={a.status === 'on' && !paused ? 'ok' : 'off'} label={a.status === 'on' ? 'On' : 'Paused'} />
                        <Button
                          busy={busy === a.id}
                          onClick={() => change(a.id, () => api(`/automations/${a.id}/${a.status === 'on' ? 'pause' : 'resume'}`, 'POST'))}
                        >
                          {a.status === 'on' ? 'Pause' : 'Switch on'}
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
                )}</Pages>
              )}
            </>
          );
        }}
      </Loading>
    </>
  );
}
