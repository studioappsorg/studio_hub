/** Screens for people who aren't signed in: invite and reset links, forgotten passwords. */

import { useState } from 'preact/hooks';
import { api, type LinkInfo, type Session } from '../api';
import { HubBrand as Brand } from '../nav';
import { Link, navigate } from '../router';
import { Button, Field, Loading, Notice, useLoad, useSubmit } from '../ui';

function Card({ children }: { children: preact.ComponentChildren }) {
  return (
    <main class="auth">
      <div class="card auth__card">
        <Brand />
        {children}
      </div>
    </main>
  );
}

/** /invite/:token and /reset/:token: choose a password, then you're signed in. */
export function ChoosePassword({ token, onDone }: { token: string; onDone: (session: Session) => void }) {
  const [link] = useLoad(() => api<LinkInfo>(`/links/${encodeURIComponent(token)}`), [token]);
  const [name, setName] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    const session = await api<Session>(`/links/${encodeURIComponent(token)}`, 'POST', {
      password,
      ...(name !== null ? { name } : {}),
    });
    onDone(session);
    navigate('/', { replace: true });
  });

  return (
    <Card>
      <Loading result={link}>
        {() =>
          link.state === 'ready' && (
            <form class="form" onSubmit={onSubmit}>
              <h1>{link.data.purpose === 'invite' ? `Join ${link.data.account}` : 'Choose a new password'}</h1>
              <p class="muted">{link.data.email}</p>
              {error && <Notice tone="error">{error}</Notice>}
              {link.data.purpose === 'invite' && (
                <Field label="Your name" value={name ?? link.data.name} onValue={setName} autoComplete="name" />
              )}
              <Field
                label="Password"
                type="password"
                hint="At least 10 characters."
                value={password}
                onValue={setPassword}
                autoComplete="new-password"
                required
              />
              <Button type="submit" variant="primary" busy={busy}>
                {link.data.purpose === 'invite' ? 'Join' : 'Save password'}
              </Button>
            </form>
          )
        }
      </Loading>
      {link.state === 'error' && (
        <p class="small">
          Ask the person who invited you for a new link, or <Link href="/forgot">reset your password</Link>.
        </p>
      )}
    </Card>
  );
}

/** /forgot: email me a reset link. /recover: I can't get into my email either. */
export function Forgot({ recover }: { recover: boolean }) {
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(recover ? '/recovery' : '/password/forgot', 'POST', { email });
    setSent(true);
  });

  return (
    <Card>
      <h1>{recover ? "Can't get into your email?" : 'Forgotten your password?'}</h1>
      {sent ? (
        <Notice tone="success">
          {recover
            ? "If that email is here, your account owner or an admin will see your request. They'll give you a link to choose a new password."
            : "If that email is here, we've sent it a link to choose a new password. Check your inbox."}
        </Notice>
      ) : (
        <form class="form" onSubmit={onSubmit}>
          <p class="muted">
            {recover
              ? "We'll ask your account owner or an admin to help you back in."
              : "We'll email you a link to choose a new one."}
          </p>
          {error && <Notice tone="error">{error}</Notice>}
          <Field label="Your email" type="email" value={email} onValue={setEmail} autoComplete="username" required />
          <Button type="submit" variant="primary" busy={busy}>
            {recover ? 'Ask for help' : 'Send the link'}
          </Button>
        </form>
      )}
      <p class="small">
        <Link href="/">Back to sign in</Link>
        {!recover && (
          <>
            {' · '}
            <Link href="/recover">Can't get into your email?</Link>
          </>
        )}
      </p>
    </Card>
  );
}
