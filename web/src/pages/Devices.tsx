import { useState } from 'preact/hooks';
import { api, type Device } from '../api';
import { Pages } from '../paging';
import { useSession } from '../session';
import { Button, Checkbox, describe, formatDate, Loading, Notice, useLoad } from '../ui';

/** Where you're signed in, and signing out of any of them (design §10.2). */
export function Devices() {
  const { signOut } = useSession();
  const [data, reload] = useLoad(() => api<{ data: Device[]; new_device_email: boolean }>('/me/sessions'));
  const [message, setMessage] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const run = (action: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setMessage(null);
    action()
      .then(() => {
        setMessage({ tone: 'success', text: done });
        reload();
      })
      .catch((e: unknown) => setMessage({ tone: 'error', text: describe(e) }))
      .finally(() => setBusy(false));
  };

  return (
    <>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <Loading result={data}>
        {() => {
          if (data.state !== 'ready') return null;
          const others = data.data.data.filter((d) => !d.current);
          return (
            <>
              <DeviceList devices={data.data.data} busy={busy}
                          onEnd={(d) => run(() => api(`/me/sessions/${d.id}`, 'DELETE'), `Signed out ${d.device}.`)} />
              {(
                <div class="row-actions row-actions--left">
                  {others.length > 1 && <Button busy={busy} onClick={() => run(() => api('/me/sessions/end-others', 'POST'), 'Signed out every other device.')}>
                    Sign out every other device
                  </Button>}
                  <Button busy={busy} onClick={() => confirm('Sign out on every device, including this one?') && run(() => api('/me/sign-out-everywhere', 'POST').then(signOut), '')}>
                    Sign out everywhere
                  </Button>
                </div>
              )}
              <section class="card">
                <h2 class="card__title">New sign-ins</h2>
                <Checkbox
                  label="Email me when I sign in from a device I haven't used before"
                  hint="If it wasn't you, you'll know to change your password straight away."
                  checked={data.data.new_device_email}
                  disabled={busy}
                  onChecked={(on) => run(() => api('/me/new-device-email', 'PUT', { on }), on ? "We'll email you." : "We won't email you.")}
                />
              </section>
            </>
          );
        }}
      </Loading>
    </>
  );
}

export function DeviceList({ devices, busy, onEnd, canEnd = true }: {
  devices: Device[];
  busy: boolean;
  onEnd: (device: Device) => void;
  canEnd?: boolean;
}) {
  if (!devices.length) return <p class="muted">Not signed in anywhere.</p>;
  return (
    <Pages items={devices} row={62} head={190}>{(shown) => (
    <table class="table devices">
      <thead>
        <tr>
          <th>Device</th>
          <th>Last used</th>
          <th>Signed in</th>
          <th class="table__actions"><span class="sr-only">Actions</span></th>
        </tr>
      </thead>
      <tbody>
        {shown.map((d) => (
          <tr key={d.id}>
            <td>
              <strong>{d.device}</strong>
              {d.current && <span class="badge badge--accent">This device</span>}
              {d.ip && <div class="muted small">{d.ip}</div>}
            </td>
            <td class="small">{formatDate(d.last_seen)}</td>
            <td class="small muted">{formatDate(d.first_seen)}</td>
            <td class="table__actions">
              {!d.current && canEnd && (
                <Button busy={busy} onClick={() => onEnd(d)}>
                  Sign out
                </Button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    )}</Pages>
  );
}
