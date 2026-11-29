import { useState } from 'preact/hooks';
import { api, type Backup } from '../api';
import { useSession } from '../session';
import { Button, describe, EmptyState, Field, formatDate, Loading, Notice, PageHeader, useLoad, useSubmit } from '../ui';
import { AccountTabs } from './AccountTabs';

const KINDS = { scheduled: 'Daily', manual: 'Made by hand', 'before-restore': 'Just before a restore' } as const;

function size(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** Backups of every app's data in this account, restores, the export, and deleting the account. */
export function Backups() {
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
      <AccountTabs />
      <PageHeader
        title="Backups"
        intro="Every app's data in this account is backed up each day. Backups are kept for two weeks."
        actions={
          <>
            {owner && (
              <a class="btn" href="/_hub/account/export" download>
                Download everything
              </a>
            )}
            <Button variant="primary" busy={busy} onClick={() => run(() => api('/backups', 'POST'), 'Backed up.')}>
              Back up now
            </Button>
          </>
        }
      />
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <Loading result={list}>
        {() =>
          list.state === 'ready' && list.data.data.length ? (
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
                {list.data.data.map((b) => (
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
          ) : (
            <EmptyState title="No backups yet">
              <p class="muted">The first one is made within a few minutes of an app being added.</p>
            </EmptyState>
          )
        }
      </Loading>
      {owner && <DeleteAccount />}
    </>
  );
}

function DeleteAccount() {
  const { session } = useSession();
  const [password, setPassword] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    if (!confirm(`Delete ${session.account.display_name}? Every app stops working for it straight away.`)) return;
    await api('/account/delete', 'POST', { password });
    location.reload();
  });
  return (
    <form class="card form narrow danger-zone" onSubmit={onSubmit}>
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
