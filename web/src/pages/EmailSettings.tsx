import { useState } from 'preact/hooks';
import { api } from '../api';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, Select, useLoad, useSubmit } from '../ui';

interface MailView {
  mail: {
    host: string; port: number; security: string; username: string; password_set: boolean;
    from_name: string; from_email: string; reply_to: string; relay_host: string; apps_use: string | null;
  };
  set_on_server: string[];
}

/** The one mail server, for StudioHub and every app. A test goes first and nothing is saved
 * unless it arrives. */
export function EmailSettings() {
  const [loaded, reload] = useLoad(() => api<MailView>('/server/settings'));
  return <Loading result={loaded}>{() => loaded.state === 'ready' && <MailForm current={loaded.data} onSaved={reload} />}</Loading>;
}

function MailForm({ current, onSaved }: { current: MailView; onSaved: () => void }) {
  const { session } = useSession();
  const m = current.mail;
  const unset = !m.from_email || m.from_email.endsWith('@localhost');
  const [host, setHost] = useState(m.host);
  const [port, setPort] = useState(String(m.port));
  const [security, setSecurity] = useState(m.security);
  const [username, setUsername] = useState(m.username);
  const [password, setPassword] = useState('');
  const [fromName, setFromName] = useState(unset ? session.account.display_name : m.from_name);
  const [fromEmail, setFromEmail] = useState(unset ? session.user.email : m.from_email);
  const [replyTo, setReplyTo] = useState(m.reply_to);
  const [testTo, setTestTo] = useState(session.user.email);
  const [saved, setSaved] = useState<string | null>(null);
  const held = current.set_on_server.some((k) => k.startsWith('smtp_') || k === 'mail_from');
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(null);
    const name = fromName.replace(/["\\<>]/g, '').trim();
    const r = await api<{ restarting: boolean }>('/server/settings/mail', 'PUT', {
      host, port: Number(port), security, username, ...(password ? { password } : {}),
      mail_from: name ? `"${name}" <${fromEmail}>` : fromEmail, reply_to: replyTo, send_test_to: testTo,
    });
    setPassword('');
    setSaved(`It works: a test email went to ${testTo}. Saved.${r.restarting ? ' StudioHub is restarting to use it.' : ''}`);
    if (!r.restarting) onSaved();
  });
  return (
    <form class="card form" onSubmit={onSubmit}>
      <h2 class="card__title">Email</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">{saved}</Notice>}
      {m.apps_use && !saved && <Notice tone="info">Your apps still send through {m.apps_use}. Saving here puts all email on the mail server below.</Notice>}
      {held && <Notice tone="info">The mail server is set in the server's own settings. Change it there.</Notice>}
      <h3 class="form__part">Mail server</h3>
      <fieldset class="form-grid bare" disabled={held}>
        <Field label="Server address" value={host} onValue={setHost} placeholder={m.relay_host || 'smtp.yourprovider.com'} required />
        <div class="form-grid">
          <Field label="Port" value={port} onValue={setPort} required />
          <Select label="Security" value={security} onValue={setSecurity} options={[['starttls', 'STARTTLS'], ['tls', 'TLS'], ['none', 'None']]} />
        </div>
        <Field label="Username" value={username} onValue={setUsername} autoComplete="off" />
        <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="new-password"
               placeholder={m.password_set ? 'Saved. Leave blank to keep it.' : ''} />
      </fieldset>
      <h3 class="form__part">Who emails come from</h3>
      <div class="form-grid">
        <Field label="Name" value={fromName} onValue={setFromName} disabled={held} required />
        <Field label="Email address" type="email" value={fromEmail} onValue={setFromEmail} disabled={held} required />
        <Field label="Replies go to (if different)" type="email" value={replyTo} onValue={setReplyTo} />
        <Field label="Send the test to" type="email" value={testTo} onValue={setTestTo} required />
      </div>
      <div class="row-actions row-actions--left">
        <Button type="submit" variant="primary" busy={busy}>Send a test and save</Button>
      </div>
    </form>
  );
}
