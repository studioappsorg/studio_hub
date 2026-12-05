import { useState } from 'preact/hooks';
import { api } from '../api';
import { HubBrand as Brand } from '../nav';
import { Button, Field, Notice, useSubmit } from '../ui';
import { slug } from './Setup';

/** The bare domain on hosted Studio Apps: start an account. */
export function Signup() {
  const [business, setBusiness] = useState('');
  const [username, setUsername] = useState('');
  const [edited, setEdited] = useState(false);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [website, setWebsite] = useState(''); // never shown: bots fill it in
  const [sent, setSent] = useState<string | null>(null);
  const host = location.host;
  const { busy, error, onSubmit } = useSubmit(async () => {
    const result = await api<{ email: string }>('/signup', 'POST', {
      business_name: business,
      username: username || slug(business),
      name,
      email,
      website,
    });
    setSent(result.email);
  });

  if (sent)
    return (
      <main class="auth">
        <div class="card auth__card">
          <Brand />
          <h1>Check your email</h1>
          <p>
            We've sent a link to <strong>{sent}</strong>. Open it to choose a password and start using{' '}
            <strong>
              {username}.{host}
            </strong>
            .
          </p>
          <p class="muted small">Nothing there? Check your spam folder, or wait a minute and try again.</p>
        </div>
      </main>
    );

  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>Start using Studio Apps</h1>
        <p class="muted">Simple apps for your business, all with one sign-in.</p>
        {error && <Notice tone="error">{error}</Notice>}
        <Field
          label="Business name"
          value={business}
          onValue={(v) => {
            setBusiness(v);
            if (!edited) setUsername(slug(v));
          }}
          required
        />
        <Field
          label="Your web address"
          hint={`Your apps will be at ${username || 'yourname'}.${host}. Lowercase letters, numbers and hyphens.`}
          value={username}
          onValue={(v) => {
            setEdited(true);
            setUsername(v.toLowerCase());
          }}
          required
        />
        <Field label="Your name" value={name} onValue={setName} autoComplete="name" required />
        <Field label="Your email" type="email" value={email} onValue={setEmail} autoComplete="email" required />
        <label class="hp" aria-hidden="true">
          Website <input tabIndex={-1} autoComplete="off" value={website} onInput={(e) => setWebsite(e.currentTarget.value)} />
        </label>
        <Button type="submit" variant="primary" busy={busy}>
          Create my account
        </Button>
      </form>
    </main>
  );
}

/** A subdomain with no account behind it. */
export function NoSuchAccount() {
  const apex = location.host.split('.').slice(1).join('.');
  return (
    <main class="auth">
      <div class="card auth__card">
        <Brand />
        <h1>There's no account here</h1>
        <p class="muted">Check the address, or start a new account.</p>
        <a class="btn btn--primary" href={`${location.protocol}//${apex}/`}>
          Start an account
        </a>
      </div>
    </main>
  );
}
