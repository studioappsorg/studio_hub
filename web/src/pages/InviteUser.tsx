import { useState } from 'preact/hooks';
import { api, type App, type ManagedUser } from '../api';
import { Link, navigate } from '../router';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';
import { AppAccess } from './AppAccess';

export function InviteUser() {
  const { session } = useSession();
  const [apps] = useLoad(() => api<{ data: App[] }>('/apps'));
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [role, setRole] = useState('user');
  const [grants, setGrants] = useState<Record<string, string>>({});
  const { busy, error, onSubmit } = useSubmit(async () => {
    const user = await api<ManagedUser & { email_problem: string | null }>('/users', 'POST', {
      email,
      name,
      role,
      grants: Object.entries(grants).map(([app, r]) => ({ app, role: r })),
    });
    navigate(`/people/${user.id}?${user.email_problem ? 'email-failed=1' : 'invited=1'}`);
  });

  return (
    <>
      <p class="small crumbs"><Link href="/people">← People</Link></p>
      <PageHeader title="Add someone" />
      <form class="card form" onSubmit={onSubmit}>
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
        <div class="row-actions row-actions--left">
          <Button type="submit" variant="primary" busy={busy}>
            Add and send the invite
          </Button>
        </div>
      </form>
    </>
  );
}
