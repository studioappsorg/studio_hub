import { useState } from 'preact/hooks';
import { api } from '../api';
import { Button, ConfirmDangerous, describe, Field, formatDate, Loading, Notice, useLoad, useSubmit } from '../ui';

interface DomainView {
  domain: string;
  address: string;
  public_ip: string;
  caddy_managed: boolean;
  previous: string | null;
  redirect_until: string | null;
  can_undo: boolean;
  apps_moving: number;
  app_addresses?: AppAddress[];
}

interface AppAddress {
  app: string;
  account: string;
  host: string;
  status: 'waiting' | 'certificate' | 'live' | 'problem';
  detail: string;
}

const ADDRESS_STATUS: Record<AppAddress['status'], string> = {
  waiting: 'Waiting for DNS',
  certificate: 'Getting a certificate',
  live: 'Live',
  problem: 'Problem',
};

/** Names of the business's own that apps serve pages on (README "App addresses"). Each app sets them. */
function AppAddresses({ rows }: { rows: AppAddress[] }) {
  if (rows.length === 0) return null;
  return (
    <div class="card">
      <h2>Apps' own addresses</h2>
      <p class="small">Pages apps serve on names of your own, like a member area. Each is set up in its app.</p>
      <table class="table">
        <thead><tr><th>Address</th><th>App</th><th>Account</th><th>State</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.host}>
              <td><a href={`https://${r.host}`} target="_blank" rel="noopener">{r.host}</a></td>
              <td>{r.app}</td>
              <td>{r.account}</td>
              <td>{ADDRESS_STATUS[r.status]}{r.detail && r.status !== 'live' ? <div class="small">{r.detail}</div> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface DnsCheck {
  domain: string;
  ok: boolean;
  found: string[];
  expected: string;
  record: { type: string; name: string; value: string };
}

interface Moved {
  domain: string;
  next_url: string;
  apps: number;
  restarting: boolean;
}

/** Settings > Domain: move StudioHub and its apps to a new address, or back within 30 days. */
export function DomainSettings() {
  const [loaded] = useLoad(() => api<DomainView>('/server/domain'));
  return (
    <Loading result={loaded}>{() => loaded.state === 'ready' && <DomainForm current={loaded.data} />}</Loading>
  );
}

function PasskeyWarning() {
  return (
    <p>
      <strong>Passkeys belong to an address.</strong> Anyone who signs in with a passkey will need to add it again at
      the new address, and use their password until then. Everyone signs in again once.
    </p>
  );
}

/** After a change: wait for the new address to answer, then go there. */
async function goTo(nextUrl: string) {
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 3000));
    try {
      await fetch(`${nextUrl}_hub/health`, { mode: 'no-cors' });
      break;
    } catch {
      // the hub is still restarting
    }
  }
  location.assign(nextUrl);
}

function DomainForm({ current }: { current: DomainView }) {
  const [domain, setDomain] = useState('');
  const [check, setCheck] = useState<DnsCheck | null>(null);
  const [confirming, setConfirming] = useState<'change' | 'undo' | null>(null);
  const [moved, setMoved] = useState<Moved | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const dns = useSubmit(async () => {
    const result = await api<DnsCheck>('/server/domain/check', 'POST', { domain });
    setCheck(result);
    if (result.ok && result.domain === current.domain) setCheck({ ...result, ok: false });
  });

  async function move(kind: 'change' | 'undo', confirm: string) {
    setBusy(true);
    setError(null);
    try {
      const result = kind === 'change'
        ? await api<Moved>('/server/domain', 'PUT', { domain: check!.domain, confirm })
        : await api<Moved>('/server/domain/undo', 'POST', { confirm });
      setConfirming(null);
      setMoved(result);
      void goTo(result.next_url);
    } catch (e) {
      setError(describe(e));
    } finally {
      setBusy(false);
    }
  }

  if (moved)
    return (
      <div class="card">
        <h2>Moving to {moved.domain}</h2>
        <p class="muted">
          StudioHub is restarting at its new address{moved.apps ? `, then moves your ${moved.apps === 1 ? 'app' : `${moved.apps} apps`} one at a time` : ''}.
          This page goes there by itself in a minute or so: sign in again when it does.
        </p>
        {!moved.restarting && <Notice tone="info">Restart StudioHub on the server to finish the move.</Notice>}
      </div>
    );

  const same = check && check.domain === current.domain;
  return (
    <>
      <div class="card">
        <p>
          StudioHub is at <strong>{current.domain || current.address}</strong>
          {current.domain && current.public_ip ? ` (this server is ${current.public_ip})` : ''}.
        </p>
        {current.apps_moving > 0 && <Notice tone="info">{current.apps_moving} app{current.apps_moving === 1 ? ' is' : 's are'} still moving to this address.</Notice>}
        {current.previous && current.redirect_until && (
          <>
            <p>
              <strong>{current.previous}</strong> sends people here until {formatDate(current.redirect_until)}. Until then
              you can go back to it.
            </p>
            <Button variant="plain" onClick={() => { setError(null); setConfirming('undo'); }}>
              Go back to {current.previous}
            </Button>
          </>
        )}
      </div>

      <form class="card form" onSubmit={check?.ok ? (e) => { e.preventDefault(); setError(null); setConfirming('change'); } : dns.onSubmit}>
        <h2>Move to a new domain</h2>
        <p class="muted">
          Your apps move with StudioHub. The old address sends people to the new one for 30 days, and you can go back
          in that time.
        </p>
        {dns.error && <Notice tone="error">{dns.error}</Notice>}
        <Field label="New domain" value={domain} onValue={(v) => { setDomain(v); setCheck(null); }} placeholder="studio.yourbusiness.com" required />
        {same && <Notice tone="info">That's StudioHub's domain already.</Notice>}
        {check && !check.ok && !same && (
          <Notice tone="info">
            <p>Add this record where you manage the domain, then check again (it can take a few minutes to work):</p>
            <p>
              <strong>{check.record.type}</strong> record · name <code>{check.record.name}</code> · value <code>{check.record.value}</code>
            </p>
            {check.found.length > 0 && <p class="small">It points at {check.found.join(', ')} at the moment.</p>}
          </Notice>
        )}
        {check?.ok && <Notice tone="success">{check.domain} points at this server.</Notice>}
        {check?.ok && <Notice tone="info"><PasskeyWarning /></Notice>}
        <div>
          <Button type="submit" variant="primary" busy={dns.busy}>
            {check?.ok ? `Move to ${check.domain}` : 'Check the domain'}
          </Button>
        </div>
      </form>

      {confirming === 'change' && check && (
        <ConfirmDangerous
          title={`Move to ${check.domain}?`}
          confirmText={check.domain}
          action={`Move to ${check.domain}`}
          busy={busy}
          error={error}
          onConfirm={() => void move('change', check.domain)}
          onCancel={() => setConfirming(null)}
        >
          <p>
            StudioHub first makes sure {check.domain} works securely; if it doesn't yet, nothing changes. Then it
            restarts there, and your apps restart one at a time with the new address.
          </p>
          <p>{current.domain || current.address} sends people to {check.domain} for 30 days. Links in emails already sent keep working in that time.</p>
          <PasskeyWarning />
        </ConfirmDangerous>
      )}
      {confirming === 'undo' && current.previous && (
        <ConfirmDangerous
          title={`Go back to ${current.previous}?`}
          confirmText={current.previous}
          action={`Go back to ${current.previous}`}
          busy={busy}
          error={error}
          onConfirm={() => void move('undo', current.previous!)}
          onCancel={() => setConfirming(null)}
        >
          <p>StudioHub and your apps move back to {current.previous}, and {current.domain} sends people there for 30 days.</p>
          <PasskeyWarning />
        </ConfirmDangerous>
      )}
      <AppAddresses rows={current.app_addresses ?? []} />
    </>
  );
}
