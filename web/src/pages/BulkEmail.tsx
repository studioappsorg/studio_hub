import { useState } from 'preact/hooks';
import { api } from '../api';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, Select, useLoad, useSubmit } from '../ui';

interface BulkView {
  mail: { host: string; from_name: string; from_email: string };
  bulk: {
    from_name: string; from_email: string; password_set: boolean;
    smtp: { host: string; port: number; security: string; username: string } | null;
  };
}

/** How Campaign's mail-outs go, where that's different from other email: their own address, their
 * own mail server, or both. A test goes first and nothing is saved unless it arrives. */
export function BulkEmail() {
  const [loaded, reload] = useLoad(() => api<BulkView>('/server/settings'));
  return <Loading result={loaded}>{() => loaded.state === 'ready' && <BulkForm current={loaded.data} onSaved={reload} />}</Loading>;
}

function BulkForm({ current, onSaved }: { current: BulkView; onSaved: () => void }) {
  const { session } = useSession();
  const { mail, bulk } = current;
  const [fromName, setFromName] = useState(bulk.from_name);
  const [fromEmail, setFromEmail] = useState(bulk.from_email);
  const [through, setThrough] = useState(bulk.smtp ? 'own' : 'same');
  const [host, setHost] = useState(bulk.smtp?.host ?? '');
  const [port, setPort] = useState(String(bulk.smtp?.port ?? 587));
  const [security, setSecurity] = useState(bulk.smtp?.security ?? 'starttls');
  const [username, setUsername] = useState(bulk.smtp?.username ?? '');
  const [password, setPassword] = useState('');
  const [testTo, setTestTo] = useState(session.user.email);
  const [saved, setSaved] = useState<string | null>(null);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(null);
    const smtp = { host, port: Number(port), security, username, ...(password ? { password } : {}) };
    await api('/server/settings/bulk', 'PUT', {
      from_name: fromName, from_email: fromEmail, smtp: through === 'own' ? smtp : null, send_test_to: testTo,
    });
    setPassword('');
    setSaved(`It works: a test email went to ${testTo}. Saved.`);
    onSaved();
  });
  return (
    <form class="card form" onSubmit={onSubmit}>
      <h2 class="card__title">Bulk email</h2>
      <p class="muted">Only for Campaign's mail-outs. Leave it alone to send them the same way as your other email.</p>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">{saved}</Notice>}
      <h3 class="form__part">Who mail-outs come from</h3>
      <div class="form-grid">
        <Field label="Name" value={fromName} onValue={setFromName} placeholder={mail.from_name} />
        <Field label="Email address" type="email" value={fromEmail} onValue={setFromEmail} placeholder={mail.from_email} />
      </div>
      <h3 class="form__part">Mail server</h3>
      <Select label="Send through" value={through} onValue={setThrough}
              options={[['same', 'The same server as other email'], ['own', 'A separate bulk server']]} />
      {through === 'own' && (
        <div class="form-grid">
          <Field label="Server address" value={host} onValue={setHost} placeholder="smtp-broadcasts.postmarkapp.com" required />
          <div class="form-grid">
            <Field label="Port" value={port} onValue={setPort} required />
            <Select label="Security" value={security} onValue={setSecurity} options={[['starttls', 'STARTTLS'], ['tls', 'TLS'], ['none', 'None']]} />
          </div>
          <Field label="Username" value={username} onValue={setUsername} autoComplete="off" />
          <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="new-password"
                 placeholder={bulk.password_set ? 'Saved. Leave blank to keep it.' : ''} />
        </div>
      )}
      <div class="form-grid">
        <Field label="Send the test to" type="email" value={testTo} onValue={setTestTo} required />
      </div>
      <div class="row-actions row-actions--left">
        <Button type="submit" variant="primary" busy={busy}>Send a test and save</Button>
      </div>
    </form>
  );
}
