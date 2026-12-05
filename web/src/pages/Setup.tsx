import { useEffect, useState } from 'preact/hooks';
import { api, type Session } from '../api';
import { HubBrand as Brand } from '../nav';
import { Button, Field, Notice, useSubmit } from '../ui';

/** Make a web-address name from a business name, the way the server's rules want it. */
export function slug(name: string): string {
  return name
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^[^a-z]+/, '')
    .slice(0, 40)
    .replace(/-+$/, '');
}

interface SetupState {
  token_required: boolean;
  address: string;
  public_ip: string;
  caddy_managed: boolean;
}

interface DnsCheck {
  domain: string;
  expected: string;
  found: string[];
  ok: boolean;
  record: { type: string; name: string; value: string };
}

type Step = 'loading' | 'code' | 'address' | 'account';

/** The address step only makes sense before the server has its own HTTPS address. */
function afterCode(s: SetupState): Step {
  return s.caddy_managed && location.protocol === 'http:' ? 'address' : 'account';
}

/** First run on a self-hosted server: the setup code, the address, then the owner. */
export function Setup({ onDone }: { onDone: (session: Session) => void }) {
  const [state, setState] = useState<SetupState | null>(null);
  const [step, setStep] = useState<Step>('loading');
  const [token, setToken] = useState(new URLSearchParams(location.search).get('code') ?? '');

  useEffect(() => {
    void (async () => {
      const s = await api<SetupState>('/setup/state');
      setState(s);
      // Coming from the old address, the code travels in the link: check it and carry on.
      const fromLink = new URLSearchParams(location.search).get('code');
      if (fromLink) history.replaceState(null, '', location.pathname);
      let needCode = s.token_required;
      if (needCode && fromLink) {
        needCode = await api('/setup/token', 'POST', { token: fromLink }).then(
          () => false,
          () => true,
        );
      }
      setStep(needCode ? 'code' : afterCode(s));
    })();
  }, []);

  if (!state || step === 'loading') return null;
  return (
    <main class="auth">
      <div class="card auth__card">
        <Brand />
        {step === 'code' && (
          <CodeStep token={token} setToken={setToken} onDone={() => setStep(afterCode(state))} />
        )}
        {step === 'address' && <AddressStep token={token} state={state} onSkip={() => setStep('account')} />}
        {step === 'account' && <AccountStep token={token} onDone={onDone} />}
      </div>
    </main>
  );
}

function CodeStep({ token, setToken, onDone }: { token: string; setToken: (t: string) => void; onDone: () => void }) {
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/setup/token', 'POST', { token });
    onDone();
  });
  return (
    <form class="form" onSubmit={onSubmit}>
      <h1>Set up Studio Apps</h1>
      <p class="muted">
        Enter the setup code shown on your server. You'll find it in your hosting provider's console, or by running{' '}
        <code>cat /srv/studio/setup-code</code> on the server.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      <Field label="Setup code" value={token} onValue={setToken} placeholder="abc123-def456-…" required />
      <Button type="submit" variant="primary" busy={busy}>
        Continue
      </Button>
    </form>
  );
}

function AddressStep({ token, state, onSkip }: { token: string; state: SetupState; onSkip: () => void }) {
  const [domain, setDomain] = useState('');
  const [check, setCheck] = useState<DnsCheck | null>(null);
  const [moving, setMoving] = useState<string | null>(null);
  const dns = useSubmit(async () => setCheck(await api<DnsCheck>('/setup/dns', 'POST', { token, domain })));
  const use = useSubmit(async () => {
    const result = await api<{ next_url: string }>('/setup/domain', 'POST', { token, domain });
    setMoving(result.next_url);
    // The hub restarts and Caddy fetches a certificate: try the new address until it answers.
    const target = `${result.next_url}?code=${encodeURIComponent(token)}`;
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, 3000));
      try {
        await fetch(`${result.next_url}_hub/health`, { mode: 'no-cors' });
        location.assign(target);
        return;
      } catch {
        // not ready yet
      }
    }
    location.assign(target);
  });

  if (moving)
    return (
      <>
        <h1>Moving to your address</h1>
        <p class="muted">Getting a security certificate for {moving}. This takes a minute or so.</p>
      </>
    );

  return (
    <form class="form" onSubmit={check?.ok ? use.onSubmit : dns.onSubmit}>
      <h1>Your address</h1>
      <p class="muted">Choose the address your team will use, such as studio.yourbusiness.com.</p>
      {(dns.error || use.error) && <Notice tone="error">{dns.error || use.error}</Notice>}
      <Field label="Address" value={domain} onValue={(v) => { setDomain(v); setCheck(null); }} placeholder="studio.yourbusiness.com" required />
      {check && !check.ok && (
        <Notice tone="info">
          <p>Add this record where you manage your domain, then check again (it can take a few minutes to work):</p>
          <p>
            <strong>{check.record.type}</strong> record · name <code>{check.record.name}</code> · value <code>{check.record.value}</code>
          </p>
          {check.found.length > 0 && <p class="small">It points at {check.found.join(', ')} at the moment.</p>}
        </Notice>
      )}
      {check?.ok && <Notice tone="success">{check.domain} points at this server.</Notice>}
      <Button type="submit" variant="primary" busy={dns.busy || use.busy}>
        {check?.ok ? 'Use this address' : 'Check the address'}
      </Button>
      <button type="button" class="btn btn--link small" onClick={onSkip}>
        Skip for now and use {state.public_ip || 'this server'}
      </button>
    </form>
  );
}

function AccountStep({ token, onDone }: { token: string; onDone: (session: Session) => void }) {
  const [business, setBusiness] = useState('');
  const [username, setUsername] = useState('');
  const [edited, setEdited] = useState(false);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    onDone(
      await api<Session>('/setup', 'POST', {
        token,
        business_name: business,
        username: username || slug(business),
        name,
        email,
        password,
      }),
    );
  });

  return (
    <form class="form" onSubmit={onSubmit}>
      <h1>Set up Studio Apps</h1>
      <p class="muted">You'll be the owner. You can invite everyone else once you're in.</p>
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
        label="Short name"
        hint="Lowercase letters, numbers and hyphens. Used for your data folder and, on hosted plans, your web address."
        value={username}
        onValue={(v) => {
          setEdited(true);
          setUsername(v.toLowerCase());
        }}
        required
      />
      <Field label="Your name" value={name} onValue={setName} autoComplete="name" required />
      <Field label="Your email" type="email" value={email} onValue={setEmail} autoComplete="username" required />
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
        Create account
      </Button>
    </form>
  );
}
