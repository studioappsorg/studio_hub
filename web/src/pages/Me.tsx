import { useState } from 'preact/hooks';
import { api } from '../api';
import { useSession } from '../session';
import { Button, Field, Notice, PageHeader, useSubmit } from '../ui';

/** Your own name, password, and signing out on every device. */
export function Me() {
  const { session, signOut } = useSession();
  const [name, setName] = useState(session.user.name);
  const [saved, setSaved] = useState<string | null>(null);
  const profile = useSubmit(async () => {
    await api('/me', 'PATCH', { name });
    setSaved('Name saved.');
  });
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const password = useSubmit(async () => {
    await api('/me/password', 'POST', { current_password: current, new_password: next });
    setCurrent('');
    setNext('');
    setSaved('Password changed. Your other devices have been signed out.');
  });
  const everywhere = useSubmit(async () => {
    if (!confirm('Sign out on every device, including this one?')) return;
    await api('/me/sign-out-everywhere', 'POST');
    await signOut();
  });

  return (
    <>
      <PageHeader title="Your details" intro={session.user.email} />
      {saved && <Notice tone="success">{saved}</Notice>}
      <form class="card form narrow" onSubmit={profile.onSubmit}>
        <h2 class="card__title">Name</h2>
        {profile.error && <Notice tone="error">{profile.error}</Notice>}
        <Field label="Your name" value={name} onValue={setName} autoComplete="name" />
        <div>
          <Button type="submit" busy={profile.busy}>
            Save
          </Button>
        </div>
      </form>
      <form class="card form narrow" onSubmit={password.onSubmit}>
        <h2 class="card__title">Password</h2>
        {password.error && <Notice tone="error">{password.error}</Notice>}
        <Field label="Current password" type="password" value={current} onValue={setCurrent} autoComplete="current-password" required />
        <Field label="New password" type="password" hint="At least 10 characters." value={next} onValue={setNext} autoComplete="new-password" required />
        <div>
          <Button type="submit" busy={password.busy}>
            Change password
          </Button>
        </div>
      </form>
      <form class="card form narrow" onSubmit={everywhere.onSubmit}>
        <h2 class="card__title">Signed in somewhere you shouldn't be?</h2>
        <p class="muted small">This signs you out on every computer and phone, including this one.</p>
        {everywhere.error && <Notice tone="error">{everywhere.error}</Notice>}
        <div>
          <Button type="submit" variant="danger" busy={everywhere.busy}>
            Sign out everywhere
          </Button>
        </div>
      </form>
    </>
  );
}
