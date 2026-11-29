import { useState } from 'preact/hooks';
import { api } from '../api';
import { useSession } from '../session';
import { Button, Field, Notice, PageHeader, Select, useSubmit } from '../ui';
import { AccountTabs } from './AccountTabs';

/** The mail server for invites and password resets: tested with a real email before saving. */
export function EmailSettings() {
  const { session } = useSession();
  const [host, setHost] = useState('');
  const [port, setPort] = useState('587');
  const [security, setSecurity] = useState('starttls');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [from, setFrom] = useState(`${session.account.display_name} <${session.user.email}>`);
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/setup/email', 'POST', {
      host, port: Number(port), security, username, password, mail_from: from, send_test_to: session.user.email,
    });
    setSaved(true);
  });
  return (
    <>
      <AccountTabs />
      <PageHeader title="Email" intro="The mail server StudioHub sends invites and password resets through." />
      {saved && <Notice tone="success">It works: a test email went to {session.user.email}. Saved.</Notice>}
      <form class="card form narrow" onSubmit={onSubmit}>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Mail server" value={host} onValue={setHost} placeholder="smtp.yourprovider.com" required />
        <div class="form-grid">
          <Field label="Port" value={port} onValue={setPort} required />
          <Select label="Security" value={security} onValue={setSecurity}
                  options={[['starttls', 'STARTTLS (usually 587)'], ['tls', 'TLS (usually 465)'], ['none', 'None']]} />
        </div>
        <Field label="Username" value={username} onValue={setUsername} autoComplete="off" />
        <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="new-password" />
        <Field label="Send as" value={from} onValue={setFrom} required />
        <div>
          <Button type="submit" variant="primary" busy={busy}>
            Send a test and save
          </Button>
        </div>
      </form>
    </>
  );
}
