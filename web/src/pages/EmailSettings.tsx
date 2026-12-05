import { useState } from 'preact/hooks';
import { api } from '../api';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';

interface MailView {
  mail: { host: string; port: number; security: string; username: string; password_set: boolean; mail_from: string; relay_host: string };
  set_on_server: string[];
}

/** The server's mail: invites, password resets, and apps' email for accounts with no sending set
 * up. A test goes first and nothing is saved unless it arrives. */
export function EmailSettings() {
  const [loaded] = useLoad(() => api<MailView>('/server/settings'));
  return (
    <>
      <PageHeader title="Email" intro="The mail server StudioHub sends invites and password resets through. Accounts that haven't set up their own sending use it too." />
      <Loading result={loaded}>{() => loaded.state === 'ready' && <MailForm current={loaded.data} />}</Loading>
    </>
  );
}

function MailForm({ current }: { current: MailView }) {
  const { session } = useSession();
  const m = current.mail;
  const [host, setHost] = useState(m.host);
  const [port, setPort] = useState(String(m.port));
  const [security, setSecurity] = useState(m.security);
  const [username, setUsername] = useState(m.username);
  const [password, setPassword] = useState('');
  const [from, setFrom] = useState(m.mail_from.includes('localhost') ? `${session.account.display_name} <${session.user.email}>` : m.mail_from);
  const [testTo, setTestTo] = useState(session.user.email);
  const [saved, setSaved] = useState<string | null>(null);
  const held = current.set_on_server.some((k) => k.startsWith('smtp_') || k === 'mail_from');
  const { busy, error, onSubmit } = useSubmit(async () => {
    const r = await api<{ restarting: boolean }>('/server/settings/mail', 'PUT', {
      host, port: Number(port), security, username, ...(password ? { password } : {}), mail_from: from, send_test_to: testTo,
    });
    setPassword('');
    setSaved(`It works: a test email went to ${testTo}. Saved.${r.restarting ? ' StudioHub is restarting to use it.' : ''}`);
  });
  return (
    <>
      {saved && <Notice tone="success">{saved}</Notice>}
      {held && <Notice tone="info">The mail server is set in the server's own settings. Change it there.</Notice>}
      <form class="card form narrow" onSubmit={onSubmit}>
        {error && <Notice tone="error">{error}</Notice>}
        <fieldset class="locked" disabled={held}>
          <Field label="Mail server" value={host} onValue={setHost} placeholder={m.relay_host || 'smtp.yourprovider.com'} required
                 hint={m.relay_host ? `The Studio Apps relay is ${m.relay_host}.` : undefined} />
          <div class="form-grid">
            <Field label="Port" value={port} onValue={setPort} required />
            <Select label="Security" value={security} onValue={setSecurity}
                    options={[['starttls', 'STARTTLS (usually 587)'], ['tls', 'TLS (usually 465)'], ['none', 'None']]} />
          </div>
          <Field label="Username" value={username} onValue={setUsername} autoComplete="off" />
          <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="new-password"
                 hint={m.password_set ? 'Saved. Leave blank to keep it.' : undefined} />
          <Field label="Send as" value={from} onValue={setFrom} required />
          <Field label="Send the test to" type="email" value={testTo} onValue={setTestTo} required />
        </fieldset>
        <div>
          <Button type="submit" variant="primary" busy={busy} disabled={held}>
            Send a test and save
          </Button>
        </div>
      </form>
    </>
  );
}
