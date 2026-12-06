import { useState } from 'preact/hooks';
import {
  api, ApiError, type Automation, type AutomationCatalog, type AutomationDraft, type AutomationStep, type CatalogAction,
  type Condition, type ConditionOp, type ManagedUser, type SavedAutomation, type Schema, type TryResult,
} from '../api';
import { appOf, eventLabel, Flow, HUB, NO_VALUE, OP_WORDS, sentence, stepWords, valueWords } from '../automation';
import { useGlanceFor } from '../glance';
import { Link, navigate } from '../router';
import { Button, ConfirmDangerous, CopyText, describe, Loading, Notice, PageHeader, StatusDot, useLoad } from '../ui';

/** A step as the editor holds it: `uid` keeps each step's fields in place when steps move. */
interface StepState extends AutomationStep {
  uid: number;
}

interface Draft extends Omit<AutomationDraft, 'steps'> {
  steps: StepState[];
}

/** An insertable value: `{{event.email}}`, `{{steps.invoice.number}}`. */
interface Insert {
  group: string;
  path: string;
  label: string;
}

let nextUid = 1;
/** Secrets of webhook steps in an automation just made, shown on its own screen this once. */
let pendingSecrets: Record<string, string> | null = null;

/** Make an automation (no id) or change one: a form for the trigger and one per step (design §6.1). */
export function AutomationEditor({ id }: { id?: string }) {
  const [data] = useLoad(
    () =>
      Promise.all([
        api<AutomationCatalog>('/automations/catalog'),
        id ? api<Automation>(`/automations/${id}`) : Promise.resolve(null),
        api<{ data: ManagedUser[] }>('/users'),
      ]),
    [id],
  );
  return (
    <Loading result={data}>
      {() =>
        data.state === 'ready' && (
          <Editor key={id ?? 'new'} id={id} catalog={data.data[0]} saved={data.data[1]} people={data.data[2].data} />
        )
      }
    </Loading>
  );
}

function fromSaved(saved: Automation | null): Draft {
  if (!saved) return { name: '', trigger: { app: '', event: '', conditions: [] }, steps: [], status: 'on' };
  return {
    name: saved.name,
    status: saved.status,
    trigger: {
      ...saved.trigger,
      conditions: saved.trigger.conditions.map((c) => ({ ...c, value: c.value == null ? '' : String(c.value) })),
    },
    steps: saved.steps.map((s) => ({ ...s, uid: nextUid++ })),
  };
}

function toBody(draft: Draft): AutomationDraft {
  return {
    name: draft.name.trim(),
    status: draft.status,
    trigger: {
      app: draft.trigger.app,
      event: draft.trigger.event,
      conditions: draft.trigger.conditions
        .filter((c) => c.field)
        .map((c) => ({ field: c.field, op: c.op, value: NO_VALUE.includes(c.op) ? null : c.value })),
    },
    steps: draft.steps.map(({ uid: _uid, ...step }) => step),
  };
}

function Editor({ id, catalog, saved, people }: {
  id?: string; catalog: AutomationCatalog; saved: Automation | null; people: ManagedUser[];
}) {
  const [draft, setDraft] = useState<Draft>(() => fromSaved(saved));
  const [busy, setBusy] = useState<'save' | 'try' | 'status' | 'delete' | null>(null);
  const [message, setMessage] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [secrets, setSecrets] = useState<Record<string, string>>(() => {
    const shown = pendingSecrets ?? {};
    pendingSecrets = null;
    return shown;
  });
  const [tried, setTried] = useState<TryResult | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  useGlanceFor(
    <section class="panel-section glance" aria-label="At a glance">
      <h3>{draft.name || 'This automation'}</h3>
      <Flow catalog={catalog} automation={toBody(draft)} />
      <p class="small">{sentence(catalog, toBody(draft))}</p>
    </section>,
    [draft],
  );

  const update = (change: Partial<Draft>) => setDraft((d) => ({ ...d, ...change }));
  const setTrigger = (change: Partial<Draft['trigger']>) => setDraft((d) => ({ ...d, trigger: { ...d.trigger, ...change } }));
  const setStep = (uid: number, change: Partial<StepState>) =>
    setDraft((d) => ({ ...d, steps: d.steps.map((s) => (s.uid === uid ? { ...s, ...change } : s)) }));

  const triggerApp = appOf(catalog, draft.trigger.app);
  const example = triggerApp?.events.find((e) => e.type === draft.trigger.event)?.example ?? {};
  const eventFields = [...paths(example), 'occurred_at'];

  const fail = (e: unknown) => {
    if (e instanceof ApiError && e.problems.length) setProblems(e.problems);
    else setMessage({ tone: 'error', text: describe(e) });
  };

  const save = (event: Event) => {
    event.preventDefault();
    setBusy('save');
    setMessage(null);
    setProblems([]);
    const body = toBody(draft);
    (id ? api<SavedAutomation>(`/automations/${id}`, 'PUT', body) : api<SavedAutomation>('/automations', 'POST', body))
      .then((result) => {
        if (!id) {
          pendingSecrets = result.secrets;
          navigate(`/automations/${result.id}`, { replace: true });
          return;
        }
        setSecrets((shown) => ({ ...shown, ...result.secrets }));
        update({ status: result.status });
        setMessage({ tone: 'success', text: 'Saved. From now on it runs with your app roles.' });
      })
      .catch(fail)
      .finally(() => setBusy(null));
  };

  const tryIt = () => {
    setBusy('try');
    setMessage(null);
    api<TryResult>('/automations/try', 'POST', toBody(draft))
      .then(setTried)
      .catch(fail)
      .finally(() => setBusy(null));
  };

  const switchTo = (status: 'on' | 'paused') => {
    setBusy('status');
    setMessage(null);
    api<Automation>(`/automations/${id}/${status === 'on' ? 'resume' : 'pause'}`, 'POST')
      .then((result) => {
        update({ status: result.status });
        setMessage({ tone: 'success', text: result.status === 'on' ? 'Switched on.' : 'Paused. Runs already going wait at their next step.' });
      })
      .catch(fail)
      .finally(() => setBusy(null));
  };

  const remove = () => {
    setBusy('delete');
    setDeleteError(null);
    api(`/automations/${id}`, 'DELETE')
      .then(() => navigate('/automations', { replace: true }))
      .catch((e: unknown) => {
        setDeleteError(describe(e));
        setBusy(null);
      });
  };

  const addStep = () =>
    setDraft((d) => ({ ...d, steps: [...d.steps, { uid: nextUid++, name: '', app: '', action: '', input: {} }] }));
  const moveStep = (uid: number, by: -1 | 1) =>
    setDraft((d) => {
      const steps = [...d.steps];
      const at = steps.findIndex((s) => s.uid === uid);
      const to = at + by;
      if (at < 0 || to < 0 || to >= steps.length) return d;
      [steps[at], steps[to]] = [steps[to]!, steps[at]!];
      return { ...d, steps };
    });
  const removeStep = (uid: number) => setDraft((d) => ({ ...d, steps: d.steps.filter((s) => s.uid !== uid) }));

  const eventInserts: Insert[] = eventFields.map((f) => ({ group: 'From the event', path: `event.${f}`, label: f.replace(/[._]/g, ' ') }));

  return (
    <>
      <p class="small">
        <Link href="/automations">← Automations</Link>
      </p>
      <PageHeader
        title={id ? saved?.name ?? 'Automation' : 'New automation'}
        intro={sentence(catalog, toBody(draft))}
        actions={
          id && (
            <>
              <StatusDot status={draft.status === 'on' ? 'ok' : 'off'} label={draft.status === 'on' ? 'On' : 'Paused'} />
              <Button busy={busy === 'status'} onClick={() => switchTo(draft.status === 'on' ? 'paused' : 'on')}>
                {draft.status === 'on' ? 'Pause' : 'Switch on'}
              </Button>
            </>
          )
        }
      />
      {Object.entries(secrets).map(([step, secret]) => (
        <Notice key={step} tone="success">
          <p>
            <strong>The signing secret for step “{step}”.</strong> Give it to whoever receives the posts, so they can
            check each one came from here. It's shown this once: copy it now.
          </p>
          <CopyText text={secret} />
        </Notice>
      ))}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      {problems.length > 0 && <Problems problems={problems} />}

      <form class="automation-editor" onSubmit={save}>
        <section class="card">
          <label class="field" for="automation-name">
            <span>Name</span>
            <input id="automation-name" value={draft.name} required maxLength={100} placeholder="Form answer to Campaign"
                   onInput={(e) => update({ name: e.currentTarget.value })} />
          </label>
        </section>

        <section class="card">
          <h2 class="card__title">When this happens</h2>
          <ChoiceSelect
            id="automation-trigger"
            label="Event"
            value={draft.trigger.app ? `${draft.trigger.app}|${draft.trigger.event}` : ''}
            onValue={(v) => {
              const [app = '', event = ''] = v.split('|');
              setTrigger({ app, event });
            }}
            empty="Choose what starts it…"
            groups={catalog.apps
              .filter((a) => a.events.length)
              .map((a) => ({
                label: a.name,
                options: a.events.map((e) => ({
                  value: `${a.slug}|${e.type}`,
                  label: eventLabel(e.type) + (e.allowed ? '' : ` (you can't open ${a.name})`),
                  disabled: !e.allowed,
                })),
              }))}
          />
          {catalog.apps.every((a) => !a.events.length) && (
            <p class="muted small">None of your apps report events yet. Add or update apps under <Link href="/apps">Apps</Link>.</p>
          )}
          {draft.trigger.event && (
            <Conditions
              conditions={draft.trigger.conditions}
              ops={catalog.conditions}
              fields={eventFields}
              onChange={(conditions) => setTrigger({ conditions })}
            />
          )}
        </section>

        {draft.steps.map((step, i) => (
          <StepCard
            key={step.uid}
            step={step}
            position={i + 1}
            last={i === draft.steps.length - 1}
            catalog={catalog}
            people={people}
            inserts={[
              ...eventInserts,
              ...draft.steps.slice(0, i).flatMap((earlier, n) => {
                const returns = appOf(catalog, earlier.app)?.actions.find((a) => a.id === earlier.action)?.returns ?? [];
                return earlier.name
                  ? returns.map((r) => ({ group: `From step ${n + 1} (${earlier.name})`, path: `steps.${earlier.name}.${r}`, label: r.replace(/_/g, ' ') }))
                  : [];
              }),
            ]}
            otherNames={draft.steps.filter((s) => s.uid !== step.uid).map((s) => s.name)}
            onChange={(change) => setStep(step.uid, change)}
            onMove={(by) => moveStep(step.uid, by)}
            onRemove={() => removeStep(step.uid)}
          />
        ))}
        {draft.steps.length < catalog.limits.steps && (
          <div class="automation-editor__add">
            <Button onClick={addStep}>{draft.steps.length ? 'Add another step' : 'Add the first step'}</Button>
          </div>
        )}

        <div class="row-actions row-actions--left automation-editor__actions">
          <Button type="submit" variant="primary" busy={busy === 'save'}>{id ? 'Save changes' : 'Save'}</Button>
          <Button busy={busy === 'try'} disabled={!draft.trigger.event || !draft.steps.length} onClick={tryIt}
                  title="See what it would do with a sample of the event. Nothing is sent or changed.">
            Test with a sample
          </Button>
          {!id && (
            <label class="check automation-editor__on">
              <input type="checkbox" checked={draft.status === 'on'} onChange={(e) => update({ status: e.currentTarget.checked ? 'on' : 'paused' })} />
              <span>Switch it on when saved</span>
            </label>
          )}
        </div>
      </form>

      {tried && <TryResultView result={tried} catalog={catalog} />}

      {id && (
        <section class="card danger-zone">
          <h2 class="card__title">Delete this automation</h2>
          <p class="muted small">Its run history goes too. Anything its runs already did in your apps stays.</p>
          <Button variant="danger" onClick={() => setDeleting(true)}>Delete…</Button>
        </section>
      )}
      {deleting && saved && (
        <ConfirmDangerous
          title={`Delete ${saved.name}?`}
          confirmText={saved.name}
          action="Delete it"
          busy={busy === 'delete'}
          error={deleteError}
          onConfirm={remove}
          onCancel={() => setDeleting(false)}
        >
          <p>It stops straight away, and its run history is deleted. This can't be undone.</p>
        </ConfirmDangerous>
      )}
    </>
  );
}

function Problems({ problems }: { problems: string[] }) {
  return (
    <Notice tone="error">
      <p><strong>{problems.length === 1 ? 'One thing to fix before it can be saved:' : `${problems.length} things to fix before it can be saved:`}</strong></p>
      <ul class="problems">
        {problems.map((p) => <li key={p}>{p}</li>)}
      </ul>
    </Notice>
  );
}

// ---------------------------------------------------------------------------- the trigger

function Conditions({ conditions, ops, fields, onChange }: {
  conditions: Condition[]; ops: ConditionOp[]; fields: string[]; onChange: (c: Condition[]) => void;
}) {
  const set = (i: number, change: Partial<Condition>) => onChange(conditions.map((c, n) => (n === i ? { ...c, ...change } : c)));
  return (
    <div class="conditions">
      <p class="conditions__intro">
        {conditions.length ? 'Only when all of these hold:' : 'It runs every time. To run only some of the time, add a condition.'}
      </p>
      {conditions.map((c, i) => {
        const field = c.field.replace(/^event\./, '');
        const known = fields.includes(field);
        return (
          <div class="condition" key={i}>
            <label class="field">
              <span class="sr-only">Condition {i + 1}: the part of the event</span>
              <select value={field} onChange={(e) => set(i, { field: `event.${e.currentTarget.value}` })}>
                {!known && <option value={field}>{field || 'Choose…'}</option>}
                {fields.map((f) => <option key={f} value={f}>{f.replace(/[._]/g, ' ')}</option>)}
              </select>
            </label>
            <label class="field">
              <span class="sr-only">Condition {i + 1}: how it compares</span>
              <select value={c.op} onChange={(e) => set(i, { op: e.currentTarget.value as ConditionOp })}>
                {ops.map((op) => <option key={op} value={op}>{OP_WORDS[op] ?? op}</option>)}
              </select>
            </label>
            {!NO_VALUE.includes(c.op) && (
              <label class="field">
                <span class="sr-only">Condition {i + 1}: the value</span>
                <input value={String(c.value ?? '')} placeholder="yes, a word or a number"
                       onInput={(e) => set(i, { value: e.currentTarget.value })} />
              </label>
            )}
            <button type="button" class="btn btn--link" onClick={() => onChange(conditions.filter((_, n) => n !== i))}>
              Remove<span class="sr-only"> condition {i + 1}</span>
            </button>
          </div>
        );
      })}
      {conditions.length < 10 && (
        <Button variant="link" onClick={() => onChange([...conditions, { field: fields[0] ? `event.${fields[0]}` : '', op: 'equals', value: '' }])}>
          Add a condition
        </Button>
      )}
      {conditions.length > 0 && <p class="muted small">Words are compared ignoring capitals. For a tick box, use yes or no.</p>}
    </div>
  );
}

// ---------------------------------------------------------------------------- the steps

function StepCard({ step, position, last, catalog, people, inserts, otherNames, onChange, onMove, onRemove }: {
  step: StepState; position: number; last: boolean; catalog: AutomationCatalog; people: ManagedUser[];
  inserts: Insert[]; otherNames: string[];
  onChange: (change: Partial<StepState>) => void; onMove: (by: -1 | 1) => void; onRemove: () => void;
}) {
  const action = appOf(catalog, step.app)?.actions.find((a) => a.id === step.action);
  const schema = action?.input ?? {};
  const required = new Set(schema.required ?? []);
  const properties = Object.entries(schema.properties ?? {});
  const groups = [...catalog.apps.filter((a) => a.slug !== HUB), ...catalog.apps.filter((a) => a.slug === HUB)]
    .filter((a) => a.actions.length)
    .map((a) => ({
      label: a.slug === HUB ? 'StudioHub (built in)' : a.name,
      options: a.actions.map((x) => ({
        value: `${a.slug}|${x.id}`,
        label: x.name + (x.allowed ? '' : a.slug === HUB ? '' : ` (your role in ${a.name} doesn't allow this)`),
        disabled: !x.allowed,
      })),
    }));

  const choose = (value: string) => {
    const [app = '', id = ''] = value.split('|');
    const base = id.split('.').pop()!.replace(/[^a-z0-9_]/g, '_').replace(/^[^a-z]+/, '') || 'step';
    onChange({ app, action: id, input: app === HUB && id === 'wait' ? { amount: 1, unit: 'days' } : {}, name: uniqueName(base, otherNames) });
  };
  const setInput = (key: string, value: unknown) => {
    const input = { ...step.input };
    if (value === undefined) delete input[key];
    else input[key] = value;
    onChange({ input });
  };

  return (
    <section class="card step-card" aria-label={`Step ${position}`}>
      <div class="card__head">
        <h2 class="card__title">{position === 1 ? 'Then do this' : `Step ${position}`}</h2>
        <span class="row-actions">
          <Button disabled={position === 1} onClick={() => onMove(-1)} title="Move up">↑<span class="sr-only"> Move step {position} up</span></Button>
          <Button disabled={last} onClick={() => onMove(1)} title="Move down">↓<span class="sr-only"> Move step {position} down</span></Button>
          <Button onClick={onRemove}>Remove<span class="sr-only"> step {position}</span></Button>
        </span>
      </div>
      <ChoiceSelect
        id={`step-${step.uid}-action`}
        label="Action"
        value={step.app ? `${step.app}|${step.action}` : ''}
        onValue={choose}
        empty="Choose what to do…"
        groups={groups}
      />
      {action?.summary && <p class="muted small">{action.summary}</p>}
      {action && (
        <div class="step-card__inputs">
          {properties.map(([key, prop]) => (
            <InputField
              key={key}
              id={`step-${step.uid}-${key}`}
              name={key}
              schema={prop}
              required={required.has(key)}
              value={step.input[key]}
              onValue={(v) => setInput(key, v)}
              inserts={inserts}
              people={step.app === HUB && step.action === 'notify' && key === 'to' ? people : null}
              fixed={step.app === HUB && step.action === 'webhook.post' && key === 'url'}
            />
          ))}
          {properties.length === 0 && <p class="muted small">Nothing to fill in.</p>}
          <StepName step={step} action={action} otherNames={otherNames} onChange={onChange} />
        </div>
      )}
    </section>
  );
}

function StepName({ step, action, otherNames, onChange }: {
  step: StepState; action: CatalogAction; otherNames: string[]; onChange: (change: Partial<StepState>) => void;
}) {
  const clash = otherNames.includes(step.name);
  const bad = !/^[a-z][a-z0-9_]{0,30}$/.test(step.name);
  return (
    <details class="advanced step-card__name" open={clash || bad}>
      <summary class="small">
        Called <code>{step.name || '…'}</code>
        {action.returns.length > 0 && <> · gives back {action.returns.map((r) => r.replace(/_/g, ' ')).join(', ')}</>}
      </summary>
      <label class="field" for={`step-${step.uid}-name`}>
        <span>Name for later steps</span>
        <input id={`step-${step.uid}-name`} value={step.name} maxLength={31}
               onInput={(e) => onChange({ name: e.currentTarget.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') })} />
        {clash && <small class="field__error">Another step has this name.</small>}
        {bad && !clash && <small class="field__error">Small letters, numbers and _, starting with a letter.</small>}
        <small class="muted">Later steps use it to reach what this step gives back, like {`{{steps.${step.name || 'name'}.${action.returns[0] ?? 'id'}}}`}.</small>
      </label>
    </details>
  );
}

/** One input of an action, shaped by its JSON Schema. Text takes values from the event or earlier steps. */
function InputField({ id, name, schema, required, value, onValue, inserts, people, fixed = false }: {
  id: string; name: string; schema: Schema; required: boolean; value: unknown;
  onValue: (value: unknown) => void; inserts: Insert[]; people: ManagedUser[] | null;
  /** Written out in full: no values from the event (a webhook's address). */
  fixed?: boolean;
}) {
  const label = (schema.title ?? LABELS[name] ?? humanise(name)) + (required ? '' : ' (optional)');
  const type = Array.isArray(schema.type) ? schema.type[0] : schema.type;
  const hint = schema.description;

  if (people) return <NotifyTo id={id} label={label} value={value} onValue={onValue} people={people} />;

  if (schema.enum) {
    const options = schema.enum.map((v) => String(v));
    const current = value == null ? '' : String(value);
    return (
      <label class="field" for={id}>
        <span>{label}</span>
        <select id={id} value={current} onChange={(e) => onValue(e.currentTarget.value || undefined)}>
          {(!required || !current) && <option value="">{required ? 'Choose…' : 'Leave out'}</option>}
          {current && !options.includes(current) && <option value={current}>{current}</option>}
          {options.map((v) => <option key={v} value={v}>{humanise(v)}</option>)}
        </select>
        {hint && <small class="muted">{hint}</small>}
      </label>
    );
  }

  if (type === 'boolean') {
    const current = value === true ? 'true' : value === false ? 'false' : value == null ? '' : String(value);
    const fromEvent = inserts.map((i) => `{{${i.path}}}`);
    return (
      <label class="field" for={id}>
        <span>{label}</span>
        <select id={id} value={current} onChange={(e) => {
          const v = e.currentTarget.value;
          onValue(v === 'true' ? true : v === 'false' ? false : v || undefined);
        }}>
          <option value="">{required ? 'Choose…' : 'Leave out'}</option>
          <option value="true">Yes</option>
          <option value="false">No</option>
          <optgroup label="The same as">
            {inserts.map((i, n) => <option key={i.path} value={fromEvent[n]}>{i.group.replace(/^From /, '')}: {i.label}</option>)}
          </optgroup>
        </select>
        {hint && <small class="muted">{hint}</small>}
      </label>
    );
  }

  const listOfText = type === 'array' && (schema.items?.type === 'string' || !schema.items);
  if (type === 'object' || (type === 'array' && !listOfText) || (!type && !schema.properties && typeof value === 'object' && value !== null)) {
    return <JsonField id={id} label={label} hint={hint} value={value} onValue={onValue} />;
  }

  const numeric = type === 'integer' || type === 'number';
  const text = listOfText
    ? Array.isArray(value) ? value.join(', ') : value == null ? '' : String(value)
    : value == null ? '' : String(value);
  const set = (raw: string) => {
    if (raw === '') return onValue(undefined);
    if (numeric && /^-?\d+(\.\d+)?$/.test(raw.trim())) return onValue(Number(raw.trim()));
    if (listOfText && !/^\s*\{\{[^}]*\}\}\s*$/.test(raw)) return onValue(raw.split(',').map((s) => s.trim()).filter(Boolean));
    onValue(raw);
  };
  const long = !numeric && !listOfText && !schema.format && (schema.maxLength === undefined ? /text|body|message|html|note/.test(name) : schema.maxLength > 300);
  const whole = numeric || schema.format === 'email' || schema.format === 'uri' || listOfText;
  const insert = (path: string) => {
    const tag = `{{${path}}}`;
    set(whole || !text ? tag : `${text}${/\s$/.test(text) ? '' : ' '}${tag}`);
  };
  return (
    <div class="field">
      <span class="field__label-row">
        <label for={id}>{label}</label>
        {inserts.length > 0 && !fixed && <InsertPicker label={label} inserts={inserts} onPick={insert} />}
      </span>
      {long ? (
        <textarea id={id} rows={4} value={text} onInput={(e) => set(e.currentTarget.value)} />
      ) : (
        <input id={id} value={text} inputMode={numeric ? 'numeric' : undefined}
               placeholder={listOfText ? 'Separate them with commas' : schema.format === 'email' ? 'name@example.com' : undefined}
               onInput={(e) => set(e.currentTarget.value)} />
      )}
      {hint && <small class="muted">{hint}</small>}
    </div>
  );
}

function InsertPicker({ label, inserts, onPick }: { label: string; inserts: Insert[]; onPick: (path: string) => void }) {
  const groups = [...new Set(inserts.map((i) => i.group))];
  return (
    <select class="insert" aria-label={`Insert a value into ${label}`} value=""
            onChange={(e) => { const v = e.currentTarget.value; e.currentTarget.value = ''; if (v) onPick(v); }}>
      <option value="">Insert a value…</option>
      {groups.map((g) => (
        <optgroup key={g} label={g}>
          {inserts.filter((i) => i.group === g).map((i) => <option key={i.path} value={i.path}>{i.label}</option>)}
        </optgroup>
      ))}
    </select>
  );
}

function JsonField({ id, label, hint, value, onValue }: {
  id: string; label: string; hint?: string; value: unknown; onValue: (value: unknown) => void;
}) {
  const [text, setText] = useState(() => (value === undefined ? '' : JSON.stringify(value, null, 2)));
  const [error, setError] = useState<string | null>(null);
  return (
    <label class="field" for={id}>
      <span>{label}</span>
      <textarea id={id} rows={5} class="mono" value={text} spellcheck={false}
                aria-invalid={error ? true : undefined}
                onInput={(e) => {
                  const raw = e.currentTarget.value;
                  setText(raw);
                  if (!raw.trim()) { setError(null); onValue(undefined); return; }
                  try {
                    onValue(JSON.parse(raw));
                    setError(null);
                  } catch {
                    setError("This isn't complete yet: check the brackets, commas and quotes.");
                  }
                }} />
      {error && <small class="field__error">{error}</small>}
      <small class="muted">{hint ?? 'Written as JSON. Values can include placeholders like {{event.email}} inside quotes.'}</small>
    </label>
  );
}

/** Who a `notify` step tells: owners, admins, or chosen people. */
function NotifyTo({ id, label, value, onValue, people }: {
  id: string; label: string; value: unknown; onValue: (value: unknown) => void; people: ManagedUser[];
}) {
  const chosen = new Set(Array.isArray(value) ? value.map(String) : []);
  const toggle = (key: string, on: boolean) => {
    const next = new Set(chosen);
    if (on) next.add(key);
    else next.delete(key);
    onValue(next.size ? [...next] : undefined);
  };
  const options: Array<[string, string]> = [
    ['owners', 'The owner'],
    ['admins', 'Owner and admins'],
    ...people.filter((p) => p.status === 'active').map((p): [string, string] => [p.id, p.name || p.email]),
  ];
  return (
    <fieldset class="notify-to" id={id}>
      <legend>{label}</legend>
      {options.map(([key, words]) => (
        <label key={key} class="check">
          <input type="checkbox" checked={chosen.has(key)} onChange={(e) => toggle(key, e.currentTarget.checked)} />
          <span>{words}</span>
        </label>
      ))}
    </fieldset>
  );
}

// ---------------------------------------------------------------------------- trying it

function TryResultView({ result, catalog }: { result: TryResult; catalog: AutomationCatalog }) {
  const app = appOf(catalog, result.event.app);
  return (
    <section class="card try-result" aria-live="polite">
      <h2 class="card__title">What it would do with a sample</h2>
      <p class="muted small">Nothing was sent, saved or changed. When it runs for real, it uses the real event.</p>
      {!result.example && (
        <Notice tone="info">{app?.name ?? 'This app'} doesn't give a sample of this event, so the steps show no values from it.</Notice>
      )}
      {result.example && (
        <details class="advanced">
          <summary>The sample from {app?.name ?? result.event.app}</summary>
          <Values values={result.event.data} />
        </details>
      )}
      {result.conditions.length > 0 && (
        <ul class="try-result__conditions">
          {result.conditions.map((c, i) => (
            <li key={i} class={c.holds ? 'is-ok' : 'is-not'}>
              <span aria-hidden="true">{c.holds ? '✓' : '✗'}</span> {c.field.replace(/^event\./, '').replace(/[._]/g, ' ')}{' '}
              {OP_WORDS[c.op]} {NO_VALUE.includes(c.op) ? '' : valueWords(c.value)}
              <span class="muted small"> (the sample has {c.actual == null || c.actual === '' ? 'nothing' : valueWords(c.actual)})</span>
            </li>
          ))}
        </ul>
      )}
      {!result.runs && (
        <Notice tone="warning">With this sample the conditions don't all hold, so it wouldn't run. Below is what the steps would do if they did.</Notice>
      )}
      <ol class="try-result__steps">
        {result.steps.map((s) => (
          <li key={s.position}>
            <strong>{capitalise(stepWords(catalog, { name: s.name, app: s.app, action: s.action, input: s.input ?? {} }))}</strong>
            {s.error ? <Notice tone="error">{s.error}</Notice> : s.input && <Values values={s.input} />}
          </li>
        ))}
      </ol>
      {result.steps.some((s) => JSON.stringify(s.input ?? {}).includes(' from ')) && (
        <p class="muted small">Values in [square brackets] come from an earlier step when it runs for real.</p>
      )}
      {result.problems.length > 0 && <Problems problems={result.problems} />}
    </section>
  );
}

function Values({ values }: { values: Record<string, unknown> }) {
  const entries = Object.entries(values);
  if (!entries.length) return <p class="muted small">No values.</p>;
  return (
    <dl class="values">
      {entries.map(([k, v]) => (
        <div key={k}>
          <dt>{humanise(k)}</dt>
          <dd>{Array.isArray(v) && v.every((x) => typeof x === 'string') ? v.join(', ') : typeof v === 'object' && v !== null ? <code>{JSON.stringify(v)}</code> : v === '' ? <span class="muted">blank</span> : String(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

// ---------------------------------------------------------------------------- small helpers

interface Choice {
  value: string;
  label: string;
  disabled?: boolean;
}

/** A select in groups, where some choices can be seen but not picked. */
function ChoiceSelect({ id, label, value, onValue, empty, groups }: {
  id: string; label: string; value: string; onValue: (v: string) => void; empty: string;
  groups: Array<{ label: string; options: Choice[] }>;
}) {
  const known = groups.some((g) => g.options.some((o) => o.value === value));
  return (
    <label class="field" for={id}>
      <span>{label}</span>
      <select id={id} value={value} onChange={(e) => onValue(e.currentTarget.value)}>
        {!value && <option value="">{empty}</option>}
        {value && !known && <option value={value}>{value.replace('|', ': ')} (no longer offered)</option>}
        {groups.map((g) => (
          <optgroup key={g.label} label={g.label}>
            {g.options.map((o) => <option key={o.value} value={o.value} disabled={o.disabled}>{o.label}</option>)}
          </optgroup>
        ))}
      </select>
    </label>
  );
}

/** Every path into an example event, like `customer.email`, a few levels deep. */
function paths(value: Record<string, unknown>, prefix = '', depth = 0): string[] {
  const out: string[] = [];
  for (const [key, item] of Object.entries(value)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (item && typeof item === 'object' && !Array.isArray(item) && depth < 2) out.push(...paths(item as Record<string, unknown>, path, depth + 1));
    else out.push(path);
  }
  return out;
}

function uniqueName(base: string, taken: string[]): string {
  const stem = base.slice(0, 28) || 'step';
  if (!taken.includes(stem)) return stem;
  for (let n = 2; ; n++) if (!taken.includes(`${stem}_${n}`)) return `${stem}_${n}`;
}

/** Words for inputs whose names don't read well on their own. */
const LABELS: Record<string, string> = { url: 'Web address', to: 'To', reply_to: 'Replies go to', list_id: 'List' };

function humanise(key: string): string {
  const words = key.replace(/[._]/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
