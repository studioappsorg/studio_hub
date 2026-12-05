import { useState } from 'preact/hooks';
import { api, type Account, type Session } from '../api';
import { HubBrand as Brand } from '../nav';
import { Link } from '../router';
import { Button, Field, Notice, useSubmit } from '../ui';

export function Login({ account, onDone }: { account: Account; onDone: (session: Session) => void }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    onDone(await api<Session>('/login', 'POST', { email, password }));
  });

  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>Sign in</h1>
        <p class="muted">{account.display_name}</p>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="username" required />
        <Field
          label="Password"
          type="password"
          value={password}
          onValue={setPassword}
          autoComplete="current-password"
          required
        />
        <Button type="submit" variant="primary" busy={busy}>
          Sign in
        </Button>
        <p class="small">
          <Link href="/forgot">Forgotten your password?</Link>
        </p>
      </form>
    </main>
  );
}
