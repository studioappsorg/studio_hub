import { useState } from 'preact/hooks';
import { api, type AutomationCatalog, type Recipe, type RecipePreview, type SavedRecipe } from '../api';
import { appOf, Flow, sentence } from '../automation';
import { Modal } from '../modal';
import { Link } from '../router';
import { useSession } from '../session';
import { Badge, Button, Checkbox, describe, Field, Loading, Notice, PageHeader, StatusDot, useLoad } from '../ui';

/** Ready-made automations (design §6.5): see what one will do, then switch it on in one go. It
 * becomes an ordinary automation that can be changed like any other. */
export function Recipes() {
  const [data, reload] = useLoad(() =>
    Promise.all([api<{ data: Recipe[] }>('/automations/recipes'), api<AutomationCatalog>('/automations/catalog')]),
  );
  const [open, setOpen] = useState<Recipe | null>(null);
  const [done, setDone] = useState<string | null>(null);

  return (
    <>
      <PageHeader
        title="Recipes"
        actions={<Link href="/automations" class="btn">Your automations</Link>}
      />
      <p class="muted">Common ways to join your apps together. Each one shows what it will do before you switch it on.</p>
      <BringIn />
      {done && <Notice tone="success">{done}</Notice>}
      <Loading result={data}>
        {() => {
          if (data.state !== 'ready') return null;
          const [list, catalog] = data.data;
          return (
            <>
              <ul class="recipe-list">
                {list.data.map((r) => (
                  <li key={r.id} class={`recipe${r.available ? '' : ' is-unavailable'}`}>
                    <div class="recipe__apps">
                      {r.apps.map((slug) => (
                        <Badge key={slug}>{appOf(catalog, slug)?.name ?? slug}</Badge>
                      ))}
                    </div>
                    <h2 class="recipe__name">{r.name}</h2>
                    <p>{r.summary}</p>
                    {r.automations.length > 0 && (
                      <p class="small">
                        {r.automations.map((a) => (
                          <span key={a.id} class="recipe__made">
                            <StatusDot status={a.status === 'on' ? 'ok' : 'off'} label={a.status === 'on' ? 'On' : 'Paused'} />{' '}
                            <Link href={`/automations/${a.id}`}>{a.name}</Link>
                          </span>
                        ))}
                      </p>
                    )}
                    <div class="recipe__end">
                      {!r.available ? (
                        <span class="muted small">{r.why_not}</span>
                      ) : r.automations.length > 0 && !r.many ? null : (
                        <Button variant={r.automations.length ? 'plain' : 'primary'} onClick={() => setOpen(r)}>
                          {r.automations.length ? 'Use it again' : 'Use this'}
                        </Button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
              {open && (
                <RecipeBox
                  recipe={open}
                  catalog={catalog}
                  onClose={(made) => {
                    setOpen(null);
                    if (made) {
                      setDone(`${made.name} is on.${made.problems.length ? ' ' + made.problems.join(' ') : ''}`);
                      reload();
                    }
                  }}
                />
              )}
            </>
          );
        }}
      </Loading>
    </>
  );
}

function RecipeBox({ recipe, catalog, onClose }: { recipe: Recipe; catalog: AutomationCatalog; onClose: (made?: SavedRecipe) => void }) {
  const [answers, setAnswers] = useState<Record<string, string>>(Object.fromEntries(recipe.asks.map((a) => [a.key, ''])));
  const [preview, setPreview] = useState<RecipePreview | null>(null);
  const [off, setOff] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const answered = recipe.asks.every((a) => answers[a.key]?.trim());

  const look = () => {
    setBusy(true);
    setError(null);
    api<RecipePreview>(`/automations/recipes/${recipe.id}/preview`, 'POST', { answers })
      .then((p) => {
        setPreview(p);
        setOff(new Set(p.links.map((l) => `${l.app}:${l.id}`))); // switching them off is the usual choice
      })
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };
  const switchOn = () => {
    setBusy(true);
    setError(null);
    api<SavedRecipe>(`/automations/recipes/${recipe.id}`, 'POST', { answers, switch_off: [...off] })
      .then((made) => onClose(made))
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };

  return (
    <Modal title={recipe.name} intro={recipe.summary} onClose={() => onClose()}>
      <div class="modal__body">
        {error && <Notice tone="error">{error}</Notice>}
        {recipe.asks.map((a) => (
          <Field
            key={a.key}
            label={a.label}
            hint={a.hint}
            value={answers[a.key] ?? ''}
            onValue={(v: string) => {
              setAnswers({ ...answers, [a.key]: v });
              setPreview(null);
            }}
          />
        ))}
        {preview && (
          <>
            <h3>What it will do</h3>
            <Flow catalog={catalog} automation={preview.automation} />
            <p>{sentence(catalog, preview.automation)}</p>
            <ol class="recipe__steps">
              {preview.try.steps.map((s) => (
                <li key={s.position}>
                  <strong>{appOf(catalog, s.app)?.name ?? 'StudioHub'}: {s.action_name}</strong>
                  {s.error ? <p class="error small">{s.error}</p> : <pre class="small">{JSON.stringify(s.input, null, 2)}</pre>}
                </li>
              ))}
            </ol>
            <p class="muted small">
              Tried with a sample {preview.try.example ? 'from the app' : '(the app gives no example, so some values are blank)'}.
              Nothing was sent.
            </p>
            {preview.try.problems.length > 0 && (
              <Notice tone="warning">{preview.try.problems.join('. ')}</Notice>
            )}
            {preview.links.length > 0 && (
              <>
                <h3>Already done by an app</h3>
                <p class="muted small">These do the same job. Leaving one on means it happens twice.</p>
                {preview.links.map((l) => {
                  const key = `${l.app}:${l.id}`;
                  return (
                    <Checkbox
                      key={key}
                      label={`Switch off ${l.app_name}'s “${l.name}”`}
                      checked={off.has(key)}
                      onChecked={(on) => {
                        const next = new Set(off);
                        if (on) next.add(key);
                        else next.delete(key);
                        setOff(next);
                      }}
                    />
                  );
                })}
              </>
            )}
          </>
        )}
      </div>
      <footer class="modal__foot">
        <Button onClick={() => onClose()}>Cancel</Button>
        {preview ? (
          <Button variant="primary" busy={busy} onClick={switchOn} disabled={preview.try.problems.length > 0}>
            Switch it on
          </Button>
        ) : (
          <Button variant="primary" busy={busy} onClick={look} disabled={!answered}>
            See what it will do
          </Button>
        )}
      </footer>
    </Modal>
  );
}


interface BringInStatus {
  contact_installed: boolean;
  apps: Array<{ slug: string; name: string }>;
  latest: {
    status: 'running' | 'done' | 'failed';
    counts: Record<string, { people: number; added: number; updated: number }>;
    problems: string[];
    finished_at: string | null;
  } | null;
}

/** With Contact installed: bring everyone the other apps know into it, once (F10). */
function BringIn() {
  const { session } = useSession();
  const [data, reload] = useLoad(() => api<BringInStatus>('/contacts/bring-in'));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (data.state !== 'ready' || !data.data.contact_installed || !data.data.apps.length) return null;
  const { apps, latest } = data.data;
  const total = latest ? Object.values(latest.counts).reduce((n, c) => n + c.added, 0) : 0;
  return (
    <section class="card">
      <h2 class="card__title">Bring in existing contacts</h2>
      <p>
        Add everyone {apps.map((a) => a.name).join(', ')} already know{apps.length === 1 ? 's' : ''} to Contact, matched by
        email. Nobody's details are overwritten, and it's safe to run again.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {latest?.status === 'running' && <Notice>Running… <Button onClick={reload}>Check again</Button></Notice>}
      {latest?.status === 'done' && <Notice tone="success">Last run: {total} new in Contact{latest.problems.length ? `. ${latest.problems.join(' ')}` : '.'}</Notice>}
      {latest?.status === 'failed' && <Notice tone="error">{latest.problems.join(' ')}</Notice>}
      {session.user.role === 'owner' ? (
        <Button busy={busy || latest?.status === 'running'} onClick={() => {
          setBusy(true);
          setError(null);
          api('/contacts/bring-in', 'POST').then(reload).catch((e: unknown) => setError(describe(e))).finally(() => setBusy(false));
        }}>{latest ? 'Run it again' : 'Bring them in'}</Button>
      ) : (
        <p class="muted small">The owner can run this.</p>
      )}
    </section>
  );
}
