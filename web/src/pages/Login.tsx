import { useState } from 'preact/hooks';
import { api, type Account, type Session } from '../api';
import { HubBrand as Brand } from '../nav';
import { createPasskey, passkeysSupported, usePasskey } from '../passkeys';
import { Link } from '../router';
import { Button, CopyText, describe, Field, Notice, useSubmit } from '../ui';

/** What signing in with a password answers: a session, or a step still to do (F9). */
type Answer =
  | Session
  | { two_step: { token: string; methods: Array<'authenticator' | 'passkey' | 'recovery'> } }
  | { set_up_two_step: { token: string } };

type Signed = Session & { recovery_codes?: string[]; recovery_codes_left?: number };

export function Login({ account, onDone }: { account: Account; onDone: (session: Session) => void }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [second, setSecond] = useState<{ token: string; methods: string[] } | null>(null);
  const [setUp, setSetUp] = useState<string | null>(null);
  const [codes, setCodes] = useState<{ session: Session; codes: string[] } | null>(null);
  const [warning, setWarning] = useState<string | null>(null);

  const finished = (s: Signed) => {
    if (s.recovery_codes?.length) setCodes({ session: s, codes: s.recovery_codes });
    else if (s.recovery_codes_left !== undefined && s.recovery_codes_left <= 3) {
      setWarning(`You have ${s.recovery_codes_left} recovery codes left. Make new ones in Your account, Security.`);
      setTimeout(() => onDone(s), 2500);
    } else onDone(s);
  };

  const { busy, error, onSubmit } = useSubmit(async () => {
    const answer = await api<Answer>('/login', 'POST', { email, password });
    if ('two_step' in answer) setSecond(answer.two_step);
    else if ('set_up_two_step' in answer) setSetUp(answer.set_up_two_step.token);
    else onDone(answer);
  });

  const [passkeyBusy, setPasskeyBusy] = useState(false);
  const [passkeyError, setPasskeyError] = useState<string | null>(null);
  const withPasskey = async (token?: string) => {
    setPasskeyBusy(true);
    setPasskeyError(null);
    try {
      const asked = await api<{ options: Record<string, unknown>; token: string }>('/login/passkey/options', 'POST', token ? { token } : {});
      const answer = await usePasskey(asked.options);
      finished(await api<Signed>('/login/passkey', 'POST', { token: asked.token, answer }));
    } catch (e: unknown) {
      setPasskeyError(e instanceof DOMException ? 'The passkey was cancelled or not found.' : describe(e));
    } finally {
      setPasskeyBusy(false);
    }
  };

  return (
    <main class="auth">
      <div class="card auth__card">
        <Brand />
        {codes ? (
          <RecoveryCodes codes={codes.codes} onDone={() => onDone(codes.session)} />
        ) : setUp ? (
          <SetUp token={setUp} onDone={finished} />
        ) : second ? (
          <SecondStep step={second} onPasskey={() => withPasskey(second.token)} passkeyBusy={passkeyBusy} passkeyError={passkeyError} onDone={finished} warning={warning} />
        ) : (
          <form onSubmit={onSubmit} class="auth__form">
            <h1>Sign in</h1>
            <p class="muted">{account.display_name}</p>
            {(error || passkeyError) && <Notice tone="error">{error ?? passkeyError}</Notice>}
            <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="username webauthn" required />
            <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="current-password" required />
            <Button type="submit" variant="primary" busy={busy}>Sign in</Button>
            {passkeysSupported() && (
              <Button busy={passkeyBusy} onClick={() => void withPasskey()}>Sign in with a passkey</Button>
            )}
            <p class="small">
              <Link href="/forgot">Forgotten your password?</Link>
            </p>
          </form>
        )}
      </div>
    </main>
  );
}

function SecondStep({ step, onPasskey, passkeyBusy, passkeyError, onDone, warning }: {
  step: { token: string; methods: string[] };
  onPasskey: () => void;
  passkeyBusy: boolean;
  passkeyError: string | null;
  onDone: (s: Signed) => void;
  warning: string | null;
}) {
  const [code, setCode] = useState('');
  const [recovery, setRecovery] = useState(!step.methods.includes('authenticator') && !step.methods.includes('passkey'));
  const { busy, error, onSubmit } = useSubmit(async () => {
    onDone(await api<Signed>('/login/code', 'POST', { token: step.token, code }));
  });
  return (
    <form onSubmit={onSubmit} class="auth__form">
      <h1>One more step</h1>
      {warning && <Notice tone="warning">{warning}</Notice>}
      {(error || passkeyError) && <Notice tone="error">{error ?? passkeyError}</Notice>}
      {step.methods.includes('passkey') && !recovery && (
        <Button variant="primary" busy={passkeyBusy} onClick={onPasskey}>Use your passkey</Button>
      )}
      {(step.methods.includes('authenticator') || recovery) && (
        <>
          <Field
            label={recovery ? 'Recovery code' : 'Code from your authenticator app'}
            value={code}
            onValue={setCode}
            autoComplete="one-time-code"
            required
          />
          <Button type="submit" variant={step.methods.includes('passkey') && !recovery ? 'plain' : 'primary'} busy={busy}>Continue</Button>
        </>
      )}
      <p class="small">
        {recovery ? (
          <Button variant="link" onClick={() => setRecovery(false)}>Back</Button>
        ) : (
          <Button variant="link" onClick={() => { setRecovery(true); setCode(''); }}>Use a recovery code instead</Button>
        )}
      </p>
    </form>
  );
}

/** The account requires two-step sign-in and this person hasn't set it up yet. */
function SetUp({ token, onDone }: { token: string; onDone: (s: Signed) => void }) {
  const [offer, setOffer] = useState<{ secret: string; grouped: string; qr_svg: string } | null>(null);
  const [code, setCode] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e: unknown) {
      setError(e instanceof DOMException ? 'The passkey was cancelled.' : describe(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div class="auth__form">
      <h1>Set up two-step sign-in</h1>
      <p class="muted">This account asks for a second step when you sign in. Choose one; you can add the other later.</p>
      {error && <Notice tone="error">{error}</Notice>}
      {!offer ? (
        <>
          {passkeysSupported() && (
            <Button variant="primary" busy={busy} onClick={() => run(async () => {
              const asked = await api<{ options: Record<string, unknown> }>('/login/set-up/passkey/options', 'POST', { token });
              const answer = await createPasskey(asked.options);
              onDone(await api<Signed>('/login/set-up/passkey', 'POST', { token, answer }));
            })}>Use a passkey on this device</Button>
          )}
          <Button busy={busy} onClick={() => run(async () => {
            setOffer(await api<{ secret: string; grouped: string; qr_svg: string }>('/login/set-up/authenticator', 'POST', { token }));
          })}>Use an authenticator app</Button>
        </>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); void run(async () => onDone(await api<Signed>('/login/set-up/authenticator/confirm', 'POST', { token, code }))); }}>
          <AuthenticatorOffer offer={offer} />
          <Field label="The 6-digit code it shows" value={code} onValue={setCode} autoComplete="one-time-code" required />
          <Button type="submit" variant="primary" busy={busy}>Turn it on</Button>
        </form>
      )}
    </div>
  );
}

export function AuthenticatorOffer({ offer }: { offer: { secret: string; grouped: string; qr_svg: string } }) {
  return (
    <>
      <p class="small">Scan this with an authenticator app (Google Authenticator, 1Password, Authy or similar):</p>
      {/* The QR code is an SVG made on the server from the secret; nothing else is in it. */}
      <div class="qr" dangerouslySetInnerHTML={{ __html: offer.qr_svg }} />
      <p class="small">Can't scan? Copy this key into the app, or type it in:</p>
      <SetupKey shown={offer.grouped} secret={offer.secret} />
    </>
  );
}

/** The authenticator key, selected whole with one click, and a Copy button that
 * copies all of it without spaces. Copying only part of it (a double-click picks one group of
 * four) gives a key that apps such as Google Authenticator reject as too short. */
function SetupKey({ shown, secret }: { shown: string; secret: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <span class="copy setup-key">
      <code class="setup-key__value" onCopy={(e) => { e.preventDefault(); e.clipboardData?.setData('text/plain', secret); }}>{shown}</code>
      <button type="button" class="copy__button" onClick={() => {
        void navigator.clipboard?.writeText(secret).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
      }}>{copied ? 'Copied' : 'Copy'}</button>
    </span>
  );
}

export function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  return (
    <div class="auth__form">
      <h1>Save your recovery codes</h1>
      <p class="muted">
        If you lose your phone or passkey, each of these gets you in once. Keep them somewhere safe, like a password
        manager. They won't be shown again.
      </p>
      <ol class="recovery-codes">{codes.map((c) => <li key={c}><code>{c}</code></li>)}</ol>
      <CopyText text={codes.join('\n')} />
      <Button variant="primary" onClick={onDone}>I've saved them</Button>
    </div>
  );
}
