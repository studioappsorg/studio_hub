import { useState } from 'preact/hooks';
import { api } from '../api';
import { BOXED } from '../bar';
import { useSession } from '../session';
import { usePath } from '../router';
import { Tabs, type Tab } from '../tabs';
import { Security } from './Security';
import { Button, Field, Notice, PageHeader, useSubmit } from '../ui';
import { Appearance } from './Appearance';
import { Devices } from './Devices';

/** Everything about the person signed in: name, password, devices and how things look. */
export function Me() {
  const path = usePath();
  if (BOXED && path === '/me/appearance') return <Appearance />;
  return (
    <>
      {!BOXED && <PageHeader title="Your account" />}
      <Tabs label="Your account" tabs={[
        ['/me', 'Details', () => <Details />],
        ['/me/password', 'Password', () => <Password />],
        ['/me/security', 'Security', () => <Security />],
        ['/me/devices', 'Devices', () => <Devices />],
        // The bar's box has Appearance on its own.
        ...(BOXED ? [] : [['/me/appearance', 'Appearance', () => <Appearance />] as Tab]),
      ]} />
    </>
  );
}

function Details() {
  const { session, refresh } = useSession();
  const owner = session.user.role === 'owner';
  const [name, setName] = useState(session.user.name);
  const [email, setEmail] = useState(session.user.email);
  const [password, setPassword] = useState('');
  const [saved, setSaved] = useState(false);
  const moving = email.trim().toLowerCase() !== session.user.email;
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api('/me', 'PATCH', { name, ...(moving ? { email, current_password: password } : {}) });
    setPassword('');
    await refresh();
    setSaved(true);
  });
  return (
    <form class="card form" onSubmit={onSubmit}>
      <h2 class="card__title">Name and email</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <div class="form-grid">
        <Field label="Your name" value={name} onValue={setName} autoComplete="name" />
        <Field label="Your email" type="email" value={email} onValue={setEmail} disabled={!owner} required
               hint={owner ? 'You sign in with this.' : `You sign in with this. Ask ${session.owner_name || 'the owner'} to change it.`} />
        {moving && <Field label="Your password, to change your email" type="password" value={password} onValue={setPassword} autoComplete="current-password" required />}
      </div>
      <div class="row-actions row-actions--left"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>
    </form>
  );
}

function Password() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api('/me/password', 'POST', { current_password: current, new_password: next });
    setCurrent('');
    setNext('');
    setSaved(true);
  });
  return (
    <form class="card form" onSubmit={onSubmit}>
      <h2 class="card__title">Change your password</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Password changed. Your other devices have been signed out.</Notice>}
      <div class="form-grid">
        <Field label="Current password" type="password" value={current} onValue={setCurrent} autoComplete="current-password" required />
        <Field label="New password" type="password" hint="At least 10 characters." value={next} onValue={setNext} autoComplete="new-password" required />
      </div>
      <div class="row-actions row-actions--left"><Button type="submit" variant="primary" busy={busy}>Change password</Button></div>
    </form>
  );
}
