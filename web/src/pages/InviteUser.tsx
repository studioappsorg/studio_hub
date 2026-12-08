import { useState } from 'preact/hooks';
import { api, type App, type ManagedUser } from '../api';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, Select, useLoad, useSubmit } from '../ui';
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
  const { busy, error, onSubmit } = useSubmit(async () => {
    const user = await api<Added>('/users', 'POST', {
      email,
      name,
      role,
      grants: Object.entries(grants).map(([app, r]) => ({ app, role: r })),
    });
    onDone(user);
  });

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
        <div class="row-actions row-actions--left">
          <Button type="submit" variant="primary" busy={busy}>
            Add and send the invite
          </Button>
        </div>
      </form>
  );
}
