import { useState } from 'preact/hooks';
import { api, type App, type ManagedUser } from '../api';
import { navigate } from '../router';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';
import { AppAccess } from './AppAccess';

export function InviteUser() {
  const { session } = useSession();
  const [apps] = useLoad(() => api<{ data: App[] }>('/apps'));
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [role, setRole] = useState('member');
  const [grants, setGrants] = useState<Record<string, string>>({});
  const { busy, error, onSubmit } = useSubmit(async () => {
    const user = await api<ManagedUser & { email_problem: string | null }>('/users', 'POST', {
      email,
      name,
      role,
      grants: Object.entries(grants).map(([app, r]) => ({ app, role: r })),
    });
    navigate(`/account/users/${user.id}?${user.email_problem ? 'email-failed=1' : 'invited=1'}`);
  });

  return (
    <>
      <PageHeader title="Invite someone" intro="They'll get an email with a link to choose a password." />
      <form class="card form narrow" onSubmit={onSubmit}>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Email" type="email" value={email} onValue={setEmail} required />
        <Field label="Name" value={name} onValue={setName} hint="Optional. They can change it later." />
        {session.user.role === 'owner' && (
          <Select
            label="Account role"
            value={role}
            onValue={setRole}
            hint="Admins can invite people and choose who opens which app."
            options={[
              ['member', 'Member'],
              ['admin', 'Admin'],
            ]}
          />
        )}
        <h2 class="card__title">Apps</h2>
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
        <div>
          <Button type="submit" variant="primary" busy={busy}>
            Send invite
          </Button>
        </div>
      </form>
    </>
  );
}
