import { useState } from 'preact/hooks';
import { api } from '../api';
import { createPasskey, passkeysSupported } from '../passkeys';
import { useSession } from '../session';
import { Button, describe, Field, formatDate, Loading, Notice, Select, useLoad } from '../ui';
import { AuthenticatorOffer, RecoveryCodes } from './Login';

interface TwoStep {
  authenticator: { id: string; added_at: string; last_used_at: string | null } | null;
  passkeys: Array<{ id: string; name: string; added_at: string; last_used_at: string | null }>;
  recovery_codes_left: number;
  required: boolean;
  policy: 'optional' | 'admins' | 'everyone';
}

type WithCodes = TwoStep & { recovery_codes?: string[] | null };

/** Your account › Security: an authenticator app, passkeys and recovery codes (F9). The owner
 * also chooses who must use two-step sign-in. */
export function Security() {
  const { session } = useSession();
  const [data, reload] = useLoad(() => api<TwoStep>('/me/two-step'));
  const [offer, setOffer] = useState<{ secret: string; grouped: string; qr_svg: string; token: string } | null>(null);
  const [code, setCode] = useState('');
  const [codes, setCodes] = useState<string[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const run = (key: string, work: () => Promise<unknown>, words?: string) => {
    setBusy(key);
    setError(null);
    setDone(null);
    work()
      .then((r) => {
        const got = (r as WithCodes | null)?.recovery_codes;
        if (got?.length) setCodes(got);
        if (words) setDone(words);
        reload();
      })
      .catch((e: unknown) => setError(e instanceof DOMException ? 'The passkey was cancelled.' : describe(e)))
      .finally(() => setBusy(null));
  };

  if (codes) return <section class="card"><RecoveryCodes codes={codes} onDone={() => setCodes(null)} /></section>;

  return (
    <Loading result={data}>
      {() => {
        if (data.state !== 'ready') return null;
        const s = data.data;
        const any = Boolean(s.authenticator) || s.passkeys.length > 0;
        return (
          <>
            {error && <Notice tone="error">{error}</Notice>}
            {done && <Notice tone="success">{done}</Notice>}
            {s.required && !any && <Notice tone="warning">This account requires two-step sign-in. Set it up below.</Notice>}

            <section class="card">
              <h2 class="card__title">Authenticator app</h2>
              {s.authenticator ? (
                <>
                  <p>On since {formatDate(s.authenticator.added_at)}. You'll be asked for a code after your password.</p>
                  <Button
                    variant="danger"
                    busy={busy === 'totp-off'}
                    onClick={() => run('totp-off', () => api(`/me/two-step/factors/${s.authenticator!.id}`, 'DELETE'), 'The authenticator app is removed.')}
                  >
                    Remove it
                  </Button>
                </>
              ) : offer ? (
                <form onSubmit={(e) => {
                  e.preventDefault();
                  run('totp', () => api<WithCodes>('/me/two-step/authenticator/confirm', 'POST', { token: offer.token, code }).then((r) => { setOffer(null); setCode(''); return r; }), 'The authenticator app is on.');
                }}>
                  <AuthenticatorOffer offer={offer} />
                  <Field label="The 6-digit code it shows" value={code} onValue={setCode} autoComplete="one-time-code" required />
                  <div class="row-actions row-actions--left">
                    <Button type="submit" variant="primary" busy={busy === 'totp'}>Turn it on</Button>
                    <Button onClick={() => setOffer(null)}>Cancel</Button>
                  </div>
                </form>
              ) : (
                <>
                  <p class="muted">A code from an app on your phone, after your password.</p>
                  <Button busy={busy === 'totp-start'} onClick={() => run('totp-start', () => api<typeof offer>('/me/two-step/authenticator', 'POST').then(setOffer))}>
                    Add an authenticator app
                  </Button>
                </>
              )}
            </section>

            <section class="card">
              <h2 class="card__title">Passkeys</h2>
              <p class="muted">Sign in with your fingerprint, face or device PIN, without a password.</p>
              {s.passkeys.length > 0 && (
                <ul class="plain-list">
                  {s.passkeys.map((p) => (
                    <li key={p.id}>
                      <span>
                        <strong>{p.name}</strong>
                        <span class="muted small"> · added {formatDate(p.added_at)}{p.last_used_at ? `, last used ${formatDate(p.last_used_at)}` : ''}</span>
                      </span>
                      <span>
                        <Button variant="link" onClick={() => {
                          const name = window.prompt('Name this passkey', p.name);
                          if (name?.trim()) run(`name-${p.id}`, () => api(`/me/two-step/factors/${p.id}`, 'PATCH', { name }));
                        }}>Rename</Button>
                        <Button variant="link" onClick={() => run(`del-${p.id}`, () => api(`/me/two-step/factors/${p.id}`, 'DELETE'), `${p.name} is removed.`)}>Remove</Button>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {passkeysSupported() ? (
                <Button busy={busy === 'passkey'} onClick={() => run('passkey', async () => {
                  const asked = await api<{ options: Record<string, unknown>; token: string }>('/me/two-step/passkeys/options', 'POST');
                  const answer = await createPasskey(asked.options);
                  return api<WithCodes>('/me/two-step/passkeys', 'POST', { token: asked.token, answer });
                }, 'The passkey is added.')}>
                  Add a passkey on this device
                </Button>
              ) : (
                <p class="small muted">This browser can't make passkeys.</p>
              )}
            </section>

            {any && (
              <section class="card">
                <h2 class="card__title">Recovery codes</h2>
                <p>{s.recovery_codes_left} of 10 left. Each gets you in once if you lose your phone or passkey.</p>
                <Button busy={busy === 'codes'} onClick={() => run('codes', () => api<WithCodes>('/me/two-step/recovery-codes', 'POST'))}>
                  Make new ones
                </Button>
                <p class="small muted">Making new ones stops the old ones working.</p>
              </section>
            )}

            {session.user.role === 'owner' && (
              <section class="card">
                <h2 class="card__title">For everyone in {session.account.display_name}</h2>
                <Select
                  label="Two-step sign-in is"
                  value={s.policy}
                  onValue={(policy) => run('policy', () => api('/account/two-step', 'PUT', { policy }), 'Saved. People it now covers set it up at their next sign-in.')}
                  options={[
                    ['optional', 'Optional'],
                    ['admins', 'Required for you and admins'],
                    ['everyone', 'Required for everyone'],
                  ]}
                  hint={!any && s.policy === 'optional' ? 'Set up your own first, so you aren\'t asked at your next sign-in.' : undefined}
                />
              </section>
            )}
          </>
        );
      }}
    </Loading>
  );
}
