import { useState } from 'preact/hooks';
import { api, type App, type Device, type ManagedUser } from '../api';
import { Link, navigate } from '../router';
import { useSession } from '../session';
import { Tabs, type Tab } from '../tabs';
import { Button, describe, Field, formatDate, Loading, Notice, PageHeader, Select, useLoad } from '../ui';
import { useGlanceFor } from '../glance';
import { AppAccess } from './AppAccess';
import { DeviceList } from './Devices';
import { ROLE_NAMES, StatusBadge } from './Users';

/** One person: their apps and roles, account role, and suspend / remove / resend invite. */
export function UserDetail({ id }: { id: string }) {
  const { session } = useSession();
  const [data, reload] = useLoad(
    () => Promise.all([api<ManagedUser>(`/users/${id}`), api<{ data: App[] }>('/apps')]),
    [id],
  );
  const [message, setMessage] = useState<{ tone: 'success' | 'error'; text: string } | null>(
    new URLSearchParams(location.search).has('invited')
      ? { tone: 'success', text: 'Invite sent.' }
      : new URLSearchParams(location.search).has('email-failed')
        ? { tone: 'error', text: "They're added, but the invite email couldn't be sent. Check the mail server, then send it again." }
        : null,
  );
  const [busy, setBusy] = useState(false);
  const loaded = data.state === 'ready' ? data.data : null;
  useGlanceFor(loaded && <PersonGlance user={loaded[0]} apps={loaded[1].data} />, [loaded]);

  const run = (action: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    setMessage(null);
    action()
      .then(() => {
        if (done) setMessage({ tone: 'success', text: done });
        reload();
      })
      .catch((e: unknown) => setMessage({ tone: 'error', text: describe(e) }))
      .finally(() => setBusy(false));
  };

  return (
    <Loading result={data}>
      {() => {
        if (data.state !== 'ready') return null;
        const [user, apps] = data.data;
        const self = user.id === session.user.id;
        const isOwner = session.user.role === 'owner';
        const canManage = !self && user.role !== 'owner' && (user.role === 'user' || isOwner);
        const canChangeApps = self || user.role === 'user' || isOwner;
        return (
          <>
            <p class="small crumbs">
              <Link href="/people">← People</Link>
            </p>
            <PageHeader
              title={user.name || user.email}
              intro={`${user.email} · ${ROLE_NAMES[user.role]} · last signed in ${formatDate(user.last_login_at)}`}
            />
            {message && <Notice tone={message.tone}>{message.text}</Notice>}
            <Tabs label={user.name || user.email} tabs={[
              [`/people/${id}`, 'Details', () => (
                <>
                  <Identity key={user.id} user={user} self={self} canManage={canManage} canEmail={canManage && isOwner}
                            onSave={(body) => run(() => api(`/users/${id}`, 'PATCH', body), 'Saved.')} busy={busy} />
                  {canManage && (
                    <section class="card">
                <h2 class="card__title">Their account</h2>
                <div class="form">
                  {isOwner && (
                    <Select
                      label="Account role"
                      value={user.role}
                      onValue={(role) => run(() => api(`/users/${id}`, 'PATCH', { role }), 'Saved.')}
                      options={[
                        ['user', 'User'],
                        ['admin', 'Admin'],
                      ]}
                    />
                  )}
                  <div class="row-actions row-actions--left">
                    {user.status === 'invited' && (
                      <Button busy={busy} onClick={() => run(() => api(`/users/${id}/invite`, 'POST'), 'Invite sent again.')}>
                        Send the invite again
                      </Button>
                    )}
                    {user.status === 'active' && (
                      <Button
                        busy={busy}
                        onClick={() =>
                          confirm(`Suspend ${user.name || user.email}? They'll be signed out at once.`) &&
                          run(() => api(`/users/${id}`, 'PATCH', { status: 'suspended' }), 'Suspended.')
                        }
                      >
                        Suspend
                      </Button>
                    )}
                    {user.status === 'suspended' && (
                      <Button busy={busy} onClick={() => run(() => api(`/users/${id}`, 'PATCH', { status: 'active' }), 'Access restored.')}>
                        Restore access
                      </Button>
                    )}
                    {isOwner && user.role === 'admin' && user.status === 'active' && (
                      <Button
                        busy={busy}
                        onClick={() => {
                          const password = prompt(
                            `Make ${user.name || user.email} the owner? You'll become an admin. Enter your password to confirm.`,
                          );
                          if (password)
                            run(async () => {
                              await api('/account/owner', 'POST', { user_id: user.id, password });
                              location.assign('/people');
                            });
                        }}
                      >
                        Make owner
                      </Button>
                    )}
                    <Button
                      variant="danger"
                      busy={busy}
                      onClick={() =>
                        confirm(`Remove ${user.name || user.email}? This can't be undone.`) &&
                        run(async () => {
                          await api(`/users/${id}`, 'DELETE');
                          navigate('/people', { replace: true });
                        })
                      }
                    >
                      Remove
                    </Button>
                  </div>
                </div>
              </section>
                  )}
                </>
              )],
              [`/people/${id}?tab=apps`, 'Apps', () => (
            <section class="card">
              <h2 class="card__title">
                Apps <StatusBadge status={user.status} />
              </h2>
              <p class="muted small">Choose which apps {self ? 'you' : 'they'} can open, and the role in each.</p>
              <AppAccess
                apps={apps.data}
                grants={user.grants}
                disabled={busy || !canChangeApps}
                onChange={(slug, role) =>
                  run(() =>
                    role
                      ? api(`/users/${id}/apps/${slug}`, 'PUT', { role })
                      : api(`/users/${id}/apps/${slug}`, 'DELETE'),
                  'Saved.')
                }
              />
            </section>
              )],
              ...(user.status === 'invited' ? [] : [[`/people/${id}?tab=devices`, 'Devices', () => <PersonDevices id={id} canEnd={canManage} />] as Tab]),
            ]} />
          </>
        );
      }}
    </Loading>
  );
}

/** Their name and email, which the owner sets. */
function Identity({ user, self, canManage, canEmail, busy, onSave }: {
  user: ManagedUser; self: boolean; canManage: boolean; canEmail: boolean; busy: boolean;
  onSave: (body: { name: string; email?: string }) => void;
}) {
  const [name, setName] = useState(user.name);
  const [email, setEmail] = useState(user.email);
  const submit = (event: Event) => {
    event.preventDefault();
    onSave({ name, ...(canEmail && email !== user.email ? { email } : {}) });
  };
  return (
    <form class="card form" onSubmit={submit}>
      <h2 class="card__title">Name and email</h2>
      <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} disabled={!canManage} required />
        <Field label="Email" type="email" value={email} onValue={setEmail} disabled={!canEmail} required hint="They sign in with this." />
      </div>
      {self && <p class="small"><Link href="/me">Change your own in Your account</Link></p>}
      {canManage && <div class="row-actions row-actions--left"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>}
    </form>
  );
}

/** The person at a glance, for the right panel. */
function PersonGlance({ user, apps }: { user: ManagedUser; apps: App[] }) {
  const names = Object.fromEntries(apps.map((a) => [a.slug, a]));
  const granted = Object.entries(user.grants);
  return (
    <>
      <h3>{user.name || user.email}</h3>
      <dl class="glance__figures">
        <div><dt>Account role</dt><dd>{ROLE_NAMES[user.role]}</dd></div>
        <div><dt>Status</dt><dd>{user.status === 'active' ? 'Can sign in' : user.status === 'invited' ? 'Invited' : 'Suspended'}</dd></div>
        <div><dt>Last signed in</dt><dd>{formatDate(user.last_login_at)}</dd></div>
        <div><dt>Apps</dt><dd>{granted.length || 'None'}</dd></div>
        {(user.teams?.length ?? 0) > 0 && (
          <div><dt>Teams</dt><dd>{user.teams!.map((t) => <Link key={t.id} href={`/people/teams/${t.id}`}>{t.name} </Link>)}</dd></div>
        )}
      </dl>
      {granted.length > 0 && (
        <ul class="plain-list small">
          {granted.map(([slug, role]) => {
            const roleName = (id: string) => names[slug]?.roles.find((r) => r.id === id)?.name ?? id;
            const from = (user.grant_sources?.[slug] ?? []).filter((s) => s.role === role);
            const where = from.map((s) => (s.from === 'team' ? `from team ${s.team?.name ?? ''}` : 'given directly'));
            return (
              <li key={slug}>
                <span>{names[slug]?.name ?? slug}</span>
                <span class="muted">
                  {roleName(role)}
                  {where.length > 0 && `, ${where.join(' and ')}`}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}

/** Where this person is signed in; admins can sign them out of a device. */
export function PersonDevices({ id, canEnd }: { id: string; canEnd: boolean }) {
  const [data, reload] = useLoad(() => api<{ data: Device[] }>(`/users/${id}/sessions`), [id]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <section class="card">
      <h2 class="card__title">Signed-in devices</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={data}>
        {() =>
          data.state === 'ready' && (
            <DeviceList
              devices={data.data.data}
              busy={busy}
              canEnd={canEnd}
              onEnd={(d) => {
                setBusy(true);
                setError(null);
                api(`/users/${id}/sessions/${d.id}`, 'DELETE')
                  .then(reload)
                  .catch((e: unknown) => setError(describe(e)))
                  .finally(() => setBusy(false));
              }}
            />
          )
        }
      </Loading>
    </section>
  );
}
