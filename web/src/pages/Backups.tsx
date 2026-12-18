import { useState } from 'preact/hooks';
import { api, type Backup } from '../api';
import { Pages } from '../paging';
import { useSession } from '../session';
import { Button, Card, describe, EmptyState, Field, formatDate, Loading, Notice, Select, TextArea, useLoad, useSubmit } from '../ui';

const KINDS = { scheduled: 'Daily', manual: 'Made by hand', 'before-restore': 'Just before a restore' } as const;

function size(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** Backups of every app's data in this account, restores, and the export. */
export function BackupList() {
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  const [list, reload] = useLoad(() => api<{ data: Backup[] }>('/backups'));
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
      <div class="row-actions row-actions--left tab-actions">
        <Button variant="primary" busy={busy} onClick={() => run(() => api('/backups', 'POST'), 'Backed up.')}>Back up now</Button>
        {owner && <a class="btn" href="/_hub/account/export" download>Download everything</a>}
      </div>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <Loading result={list}>
        {() =>
          list.state === 'ready' && list.data.data.length ? (
            <Pages items={list.data.data} row={54}>{(shown) => (
            <table class="table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>Kind</th>
                  <th>Size</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {shown.map((b) => (
                  <tr key={b.id}>
                    <td>{formatDate(b.created_at)}</td>
                    <td class="small">
                      {KINDS[b.kind]}
                      {b.offsite && <div class={b.offsite === 'copied' ? 'muted' : 'field__error'}>Off-site: {b.offsite}</div>}
                    </td>
                    <td class="small">{size(b.bytes)}</td>
                    <td class="table__actions">
                      {owner && (
                        <Button
                          busy={busy}
                          onClick={() =>
                            confirm(
                              `Put everything back as it was on ${formatDate(b.created_at)}? Changes made since then ` +
                                'are replaced (a backup of how things are now is made first).',
                            ) && run(() => api(`/backups/${b.id}/restore`, 'POST', { confirm: true }), 'Restored.')
                          }
                        >
                          Restore
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            )}</Pages>
          ) : (
            <EmptyState title="No backups yet">
              <p class="muted">The first one is made within a few minutes of an app being added.</p>
            </EmptyState>
          )
        }
      </Loading>
    </>
  );
}

interface Offsite {
  kind: 's3' | 'b2' | 'sftp';
  bucket?: string; prefix?: string; endpoint?: string; region?: string; access_key_id?: string;
  key_id?: string; host?: string; port?: number; username?: string; path?: string;
  secrets_set: string[];
  where: string;
}

interface ServerSettings {
  backups: { every_hours: number; keep: number; command: string };
  offsite: Offsite | null;
  recovery: { waiting: boolean; public: string };
  rclone: boolean;
  set_on_server: string[];
}

/** Self-hosted owners: how often and how many (design §9). */
export function BackupSchedule() {
  const [loaded] = useLoad(() => api<ServerSettings>('/server/settings'));
  return (
    <Loading result={loaded}>
      {() => loaded.state === 'ready' && <><BackupForm current={loaded.data} /><ServerBackups /></>}
    </Loading>
  );
}

/** Self-hosted owners: a copy of each backup somewhere else. */
export function OffsiteSettings() {
  const [loaded, reload] = useLoad(() => api<ServerSettings>('/server/settings'));
  return (
    <Loading result={loaded}>
      {() => loaded.state === 'ready' && <>
        <OffsiteForm current={loaded.data} onSaved={reload} />
        <RecoveryKey current={loaded.data} onChanged={reload} />
      </>}
    </Loading>
  );
}

/** Off-site copies are encrypted; the recovery key opens them on a new server (hub 0.22). */
function RecoveryKey({ current, onChanged }: { current: ServerSettings; onChanged: () => void }) {
  const [downloaded, setDownloaded] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const post = (path: string) => {
    setBusy(true);
    api(path, 'POST').then(() => { setAsking(false); setDownloaded(false); onChanged(); }).finally(() => setBusy(false));
  };
  return (
    <section class="card">
      <h2 class="card__title">Recovery key</h2>
      <p class="muted">Copies leave the server encrypted, so whoever keeps them can't read them. This server can open its
        own; the recovery key opens them anywhere else, if this server is ever lost.</p>
      {current.recovery.waiting ? (
        <>
          <Notice tone="warning">Download the recovery key and keep it somewhere safe, away from this server (a password
            manager is ideal). Without it, off-site copies can't be opened if the server is lost.</Notice>
          <div class="row-actions row-actions--left">
            <a class="btn btn--primary" href="/_hub/server/recovery-key" download onClick={() => setDownloaded(true)}>Download the recovery key</a>
            <Button disabled={!downloaded} busy={busy} onClick={() => post('/server/recovery-key/kept')}>I've kept it safe</Button>
          </div>
          <p class="small muted">Once you say it's kept, this server forgets it.</p>
        </>
      ) : (
        <>
          <p>Kept. Its public half: <code class="small">{current.recovery.public}</code></p>
          {asking ? (
            <Notice tone="warning" action={<>
              <Button variant="primary" busy={busy} onClick={() => post('/server/recovery-key/new')}>Make a new one</Button>
              <Button onClick={() => setAsking(false)}>Keep this one</Button>
            </>}>Copies from now on will need the new key. Older copies still need the old one, so keep that too.</Notice>
          ) : <Button onClick={() => setAsking(true)}>Lost it? Make a new one…</Button>}
        </>
      )}
      <p class="small muted">On a new server: <code>studiohub open-backup FILE --key recovery-key.txt</code>, or the age tool.</p>
    </section>
  );
}

function BackupForm({ current }: { current: ServerSettings }) {
  const [every, setEvery] = useState(String(current.backups.every_hours));
  const [keep, setKeep] = useState(String(current.backups.keep));
  const [command, setCommand] = useState(current.backups.command);
  const [saved, setSaved] = useState<string | null>(null);
  const [test, setTest] = useState<{ ok: boolean; output: string } | null>(null);
  const [testing, setTesting] = useState(false);
  const held = (key: string) => current.set_on_server.includes(key);
  const { busy, error, onSubmit } = useSubmit(async () => {
    const r = await api<{ restarting: boolean }>('/server/settings/backups', 'PUT', {
      every_hours: Number(every), keep: Number(keep), command: command.trim(),
    });
    setSaved(r.restarting ? 'Saved. StudioHub is restarting to use them; this takes a few seconds.' : 'Saved. Restart StudioHub to use them.');
  });
  const runTest = () => {
    setTesting(true);
    setTest(null);
    api<{ ok: boolean; output: string }>('/server/settings/backups/test', 'POST', { command: command.trim() })
      .then(setTest)
      .catch((e: unknown) => setTest({ ok: false, output: describe(e) }))
      .finally(() => setTesting(false));
  };
  const onServer = 'Set on the server: change it in its settings file.';
  return (
    <form class="card form" onSubmit={onSubmit}>
      <h2 class="card__title">Schedule</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">{saved}</Notice>}
      <div class="form-grid">
        <Field label="Back up every (hours)" type="number" value={every} onValue={setEvery} disabled={held('backup_every_hours')}
               hint={held('backup_every_hours') ? onServer : '24 is once a day. 0 turns scheduled backups off.'} />
        <Field label="Backups to keep" type="number" value={keep} onValue={setKeep} disabled={held('backup_keep')}
               hint={held('backup_keep') ? onServer : 'For each account, and for the server.'} />
      </div>
      <details class="advanced" open={Boolean(command) && !current.offsite}>
        <summary class="small">Advanced: copy off the server with your own command</summary>
        <Field label="Copy each backup off the server with" value={command} onValue={setCommand} disabled={held('backup_command')}
               placeholder="rclone copy {path} b2:my-bucket/studio/{account}/{name}"
               hint={held('backup_command') ? onServer : '{path} is the backup\'s folder, {account} whose it is and {name} the folder\'s name. The Off-site copy tab writes this for you.'} />
        <Button busy={testing} disabled={!command.trim()} onClick={runTest}>Test the command</Button>
      </details>
      <div class="row-actions row-actions--left">
        <Button type="submit" variant="primary" busy={busy}>Save</Button>
      </div>
      {test && (
        <Notice tone={test.ok ? 'success' : 'error'}>
          {test.ok ? 'It worked: a small test folder was copied.' : "It didn't work."}
          {test.output && <pre class="job__log">{test.output}</pre>}
        </Notice>
      )}
    </form>
  );
}

const OFFSITE_KINDS: [Offsite['kind'], string][] = [['b2', 'Backblaze B2'], ['s3', 'S3-compatible storage'], ['sftp', 'A server, by SFTP']];

/** Off-site copies as a form (S3-compatible, Backblaze B2, SFTP): a test copy first, then saved. */
function OffsiteForm({ current, onSaved }: { current: ServerSettings; onSaved: () => void }) {
  const o = current.offsite;
  const [kind, setKind] = useState<Offsite['kind']>(o?.kind ?? 'b2');
  const [v, setV] = useState<Record<string, string>>({
    bucket: o?.bucket ?? '', prefix: o?.prefix ?? 'studio', endpoint: o?.endpoint ?? '', region: o?.region ?? '',
    access_key_id: o?.access_key_id ?? '', key_id: o?.key_id ?? '', host: o?.host ?? '', port: String(o?.port ?? 22),
    username: o?.username ?? '', path: o?.path ?? '/srv/studio-backups', secret: '', private_key: '',
  });
  const [done, setDone] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const set = (key: string) => (value: string) => setV({ ...v, [key]: value });
  const held = current.set_on_server.includes('backup_command');
  const sameKind = o?.kind === kind;
  const secretHint = (name: string) => (sameKind && o?.secrets_set.includes(name) ? 'Saved. Leave blank to keep it.' : undefined);
  const { busy, error, onSubmit } = useSubmit(async () => {
    const body: Record<string, unknown> = { kind };
    if (kind === 's3') Object.assign(body, { bucket: v.bucket, prefix: v.prefix, endpoint: v.endpoint, region: v.region, access_key_id: v.access_key_id, secret_access_key: v.secret || null });
    if (kind === 'b2') Object.assign(body, { bucket: v.bucket, prefix: v.prefix, key_id: v.key_id, application_key: v.secret || null });
    if (kind === 'sftp') Object.assign(body, { host: v.host, port: Number(v.port) || 22, username: v.username, path: v.path, password: v.secret || null, private_key: v.private_key || null });
    const r = await api<{ restarting: boolean; offsite: Offsite }>('/server/settings/offsite', 'PUT', body);
    setV({ ...v, secret: '', private_key: '' });
    setDone(`It works: a test folder was copied to ${r.offsite.where}. Saved${r.restarting ? '; StudioHub is restarting to use it' : ''}.`);
    onSaved();
  });
  const remove = () => {
    if (!confirm('Stop copying backups off this server? Copies already made stay where they are.')) return;
    setRemoving(true);
    api('/server/settings/offsite', 'DELETE').then(onSaved).finally(() => setRemoving(false));
  };

  return (
    <form class="card form" onSubmit={onSubmit}>
      <h2 class="card__title">Off-site copy</h2>
      <p class="muted small">A copy of every backup somewhere other than this server, so a lost server doesn't mean lost data.</p>
      {o && <Notice tone="info">Copied to {o.kind === 'sftp' ? `${o.username}@${o.host}:${o.where}` : o.where} after each backup.</Notice>}
      {held && <Notice tone="info">The off-site command is set in the server's own settings. Change it there.</Notice>}
      {!current.rclone && <Notice tone="info">This StudioHub doesn't include rclone yet. Update StudioHub, or use your own command under Advanced on the Backup schedule tab.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      {done && <Notice tone="success">{done}</Notice>}
      <fieldset class="locked" disabled={held || !current.rclone}>
        <Select label="Where" value={kind} onValue={(k) => setKind(k as Offsite['kind'])} options={OFFSITE_KINDS} />
        {kind !== 'sftp' ? (
          <div class="form-grid">
            <Field label="Bucket" value={v.bucket} onValue={set('bucket')} required />
            <Field label="Folder in the bucket" value={v.prefix} onValue={set('prefix')} />
            {kind === 's3' && <Field label="Endpoint" value={v.endpoint} onValue={set('endpoint')} placeholder="https://s3.example.com" hint="Leave blank for Amazon S3." />}
            {kind === 's3' && <Field label="Region" value={v.region} onValue={set('region')} placeholder="us-east-1" />}
            {kind === 's3'
              ? <Field label="Access key ID" value={v.access_key_id} onValue={set('access_key_id')} autoComplete="off" required />
              : <Field label="Key ID" value={v.key_id} onValue={set('key_id')} autoComplete="off" required />}
            <Field label={kind === 's3' ? 'Secret access key' : 'Application key'} type="password" value={v.secret} onValue={set('secret')}
                   autoComplete="new-password" hint={secretHint(kind === 's3' ? 'secret_access_key' : 'application_key')} />
          </div>
        ) : (
          <div class="form-grid">
            <Field label="Server" value={v.host} onValue={set('host')} placeholder="backup.example.com" required />
            <Field label="Port" value={v.port} onValue={set('port')} />
            <Field label="Username" value={v.username} onValue={set('username')} autoComplete="off" required />
            <Field label="Folder on the server" value={v.path} onValue={set('path')} />
            <Field label="Password" type="password" value={v.secret} onValue={set('secret')} autoComplete="new-password" hint={secretHint('password')} />
            <TextArea label="Or a private key" value={v.private_key} onValue={set('private_key')} rows={3}
                      hint={secretHint('private_key') ?? 'Paste the whole key, starting -----BEGIN.'} />
          </div>
        )}
      </fieldset>
      <div class="row-actions row-actions--left">
        <Button type="submit" variant="primary" busy={busy} disabled={held || !current.rclone}>Test and save</Button>
        {o && <Button variant="danger" busy={removing} disabled={held} onClick={remove}>Stop copying off the server</Button>}
      </div>
    </form>
  );
}

interface ServerBackup { id: string; kind: 'scheduled' | 'manual'; bytes: number; offsite: string; created_at: string }

/** What no account owns: the apps' install-wide data and StudioHub's own. */
function ServerBackups() {
  const [list, reload] = useLoad(() => api<{ data: ServerBackup[] }>('/server/backups'));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const now = () => {
    setBusy(true);
    setError(null);
    api('/server/backups', 'POST').then(reload).catch((e: unknown) => setError(describe(e))).finally(() => setBusy(false));
  };
  return (
    <Card title="The server's own backups">
      <p class="muted">Each app's install-wide data and StudioHub's own, such as who can sign in. Made on the same schedule.</p>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={list}>
        {() =>
          list.state === 'ready' && list.data.data.length ? (
            <ul class="plain-list">
              {list.data.data.slice(0, 5).map((b) => (
                <li key={b.id}>
                  {formatDate(b.created_at)} · {b.kind === 'manual' ? 'Made by hand' : 'Scheduled'} · {size(b.bytes)}
                  {b.offsite && <span class={b.offsite === 'copied' ? 'muted' : 'field__error'}> · Off-site: {b.offsite}</span>}
                </li>
              ))}
            </ul>
          ) : (
            <p class="muted">None yet. The first is made within a few minutes.</p>
          )
        }
      </Loading>
      <div class="row-actions row-actions--left"><Button busy={busy} onClick={now}>Back up the server now</Button></div>
    </Card>
  );
}

export function DeleteAccount() {
  const { session } = useSession();
  const [password, setPassword] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    if (!confirm(`Delete ${session.account.display_name}? Every app stops working for it straight away.`)) return;
    await api('/account/delete', 'POST', { password });
    location.reload();
  });
  return (
    <form class="card form danger-zone" onSubmit={onSubmit}>
      <h2 class="card__title">Delete this account</h2>
      <p class="muted small">
        Apps stop working for everyone here straight away. You have two weeks to change your mind; after that
        everything is deleted for good. Download everything first if you want a copy.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      <Field label="Your password" type="password" value={password} onValue={setPassword} autoComplete="current-password" required />
      <div>
        <Button type="submit" variant="danger" busy={busy}>
          Delete account
        </Button>
      </div>
    </form>
  );
}

/** Shown on every screen while the account waits to be deleted. */
export function DeletionBanner() {
  const { session } = useSession();
  const [busy, setBusy] = useState(false);
  if (!session.account.delete_after) return null;
  const owner = session.user.role === 'owner';
  return (
    <div class="banner">
      <span>
        This account will be deleted on <strong>{formatDate(session.account.delete_after)}</strong>. Apps are switched
        off until then.
      </span>
      {owner && (
        <Button
          busy={busy}
          onClick={() => {
            setBusy(true);
            void api('/account/keep', 'POST').then(() => location.reload());
          }}
        >
          Keep the account
        </Button>
      )}
    </div>
  );
}
