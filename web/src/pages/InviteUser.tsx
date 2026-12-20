import { useEffect, useState } from 'preact/hooks';
import { api, ApiError, type App, type InviteField, type ManagedUser, type Team } from '../api';
import { useSession } from '../session';
import { Button, Checkbox, Field, Loading, Notice, Select, useLoad, useSubmit } from '../ui';
import { AppAccess } from './AppAccess';

export type Added = ManagedUser & { email_problem: string | null };

/** Their name, email and apps, inside the Add someone box. */
export function InviteUser({ onDone }: { onDone: (user: Added) => void }) {
  const { session } = useSession();
  const [apps] = useLoad(() => api<{ data: App[] }>('/apps'));
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [role, setRole] = useState('user');
  const [grants, setGrants] = useState<Record<string, string>>({});
  const [teams] = useLoad(() => api<{ data: Team[] }>('/teams'));
  const [joined, setJoined] = useState<Set<string>>(new Set());
  const [options, setOptions] = useState<Record<string, Record<string, string | number>>>({});
  const [problems, setProblems] = useState<Record<string, Record<string, string>>>({});
  const { busy, error, onSubmit } = useSubmit(async () => {
    setProblems({});
    try {
      const user = await api<Added>('/users', 'POST', {
        email,
        name,
        role,
        grants: Object.entries(grants).map(([app, r]) => ({ app, role: r })),
        teams: [...joined],
        app_options: Object.fromEntries(Object.entries(options).filter(([slug]) => slug in grants)),
      });
      onDone(user);
    } catch (e) {
      if (e instanceof ApiError) setProblems(e.appProblems);
      throw e;
    }
  });
  const asking =
    apps.state === 'ready' ? apps.data.data.filter((a) => a.invite_options && a.slug in grants) : [];

  return (
      <form class="form modal__body" onSubmit={onSubmit}>
        {error && <Notice tone="error">{error}</Notice>}
        <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} required />
        <Field label="Email" type="email" value={email} onValue={setEmail} required hint="They sign in with this." />
        {session.user.role === 'owner' && (
          <Select
            label="Account role"
            value={role}
            onValue={setRole}
            hint="Admins can invite people and choose who opens which app."
            options={[
              ['user', 'User'],
              ['admin', 'Admin'],
            ]}
          />
        )}
        </div>
        <h2 class="card__title">Apps they can open</h2>
        <Loading result={apps}>
          {() =>
            apps.state === 'ready' && (
              <AppAccess
                apps={apps.data.data}
                grants={grants}
                onChange={(slug, r) =>
                  setGrants((g) => {
                    const next = { ...g };
                    if (r) next[slug] = r;
                    else delete next[slug];
                    return next;
                  })
                }
              />
            )
          }
        </Loading>
        {asking.map((a) => (
          <AppOptions
            key={a.slug}
            app={a}
            name={name}
            email={email}
            values={options[a.slug] ?? {}}
            problems={problems[a.slug] ?? {}}
            onValues={(v) => setOptions((o) => ({ ...o, [a.slug]: v }))}
          />
        ))}
        {teams.state === 'ready' && teams.data.data.length > 0 && (
          <>
            <h2 class="card__title">Teams</h2>
            {teams.data.data.map((t) => (
              <Checkbox
                key={t.id}
                label={t.name}
                hint={t.apps.map((a) => `${a.name} (${a.role_name})`).join(', ') || undefined}
                checked={joined.has(t.id)}
                onChecked={(on) => {
                  const next = new Set(joined);
                  if (on) next.add(t.id);
                  else next.delete(t.id);
                  setJoined(next);
                }}
              />
            ))}
          </>
        )}
        <div class="row-actions row-actions--left">
          <Button type="submit" variant="primary" busy={busy}>
            Add and send the invite
          </Button>
        </div>
      </form>
  );
}

/** What an app asks for when someone's invited (an app whose manifest says invite_options). */
function AppOptions({
  app,
  name,
  email,
  values,
  problems,
  onValues,
}: {
  app: App;
  name: string;
  email: string;
  values: Record<string, string | number>;
  problems: Record<string, string>;
  onValues: (values: Record<string, string | number>) => void;
}) {
  const [fields, setFields] = useState<InviteField[] | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  const [edited, setEdited] = useState(false);
  const [local, setLocal] = useState('');
  const [domain, setDomain] = useState('');

  useEffect(() => {
    const q = new URLSearchParams({ name, email });
    api<{ fields: InviteField[]; problem?: string }>(`/users/invite-options/${app.slug}?${q}`)
      .then((r) => {
        setFields(r.fields);
        setTrouble(r.problem ?? null);
        const start: Record<string, string | number> = {};
        for (const f of r.fields) {
          if (f.type === 'address') {
            const l = String(f.value || firstName(name));
            const d = f.domain ?? f.domains?.[0] ?? '';
            setLocal(l);
            setDomain(d);
            start[f.key] = l ? `${l}@${d}` : '';
          } else if (f.value !== undefined) start[f.key] = f.value;
        }
        onValues({ ...start, ...values });
      })
      .catch(() => setTrouble(`${app.name} isn't answering. Try again in a minute.`));
    // Asked once when the app is ticked; the name's suggestion is followed below.
  }, [app.slug]);

  // Until the address is typed in, it follows the person's first name.
  useEffect(() => {
    if (edited || !fields) return;
    const field = fields.find((f) => f.type === 'address');
    const first = firstName(name);
    if (!field || !first) return;
    setLocal(first);
    onValues({ ...values, [field.key]: `${first}@${domain}` });
  }, [name]);

  if (trouble) return <Notice tone="error">{trouble}</Notice>;
  if (!fields || fields.length === 0) return null;
  return (
    <>
      <h2 class="card__title">{app.name}</h2>
      <div class="form-grid">
        {fields.map((f) => {
          if (f.type === 'address') {
            const set = (l: string, d: string) => {
              setLocal(l);
              setDomain(d);
              onValues({ ...values, [f.key]: `${l}@${d}` });
            };
            return [
              <Field
                key={f.key}
                label={f.label}
                value={local}
                onValue={(l) => {
                  setEdited(true);
                  set(l.trim().toLowerCase(), domain);
                }}
                hint={f.hint}
                error={problems[f.key]}
                required
              />,
              <Select
                key={`${f.key}-domain`}
                label="Domain"
                value={domain}
                onValue={(d) => set(local, d)}
                options={(f.domains ?? [domain]).map((d) => [d, `@${d}`])}
              />,
            ];
          }
          return (
            <Field
              key={f.key}
              label={f.label}
              type={f.type === 'number' ? 'number' : 'text'}
              value={String(values[f.key] ?? '')}
              onValue={(v) =>
                onValues({ ...values, [f.key]: f.type === 'number' ? clamp(Number(v) || 0, f.min, f.max) : v })
              }
              hint={f.hint}
              error={problems[f.key]}
            />
          );
        })}
      </div>
    </>
  );
}

function clamp(n: number, min = 0, max = Number.MAX_SAFE_INTEGER): number {
  return Math.min(Math.max(Math.round(n), min), max);
}

function firstName(name: string): string {
  return name.trim().split(/\s+/)[0]?.toLowerCase().replace(/[^a-z0-9._-]/g, '') ?? '';
}
