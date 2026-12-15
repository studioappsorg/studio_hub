import { useEffect, useState } from 'preact/hooks';
import { api, type App, type ManagedUser, type RecoveryRequest } from '../api';
import { AppIcon } from '../icons';
import { Modal } from '../modal';
import { Pages } from '../paging';
import { Link, navigate, usePath } from '../router';
import { useSession } from '../session';
import { Tabs, type Tab } from '../tabs';
import { Button, CopyText, describe, formatDate, Loading, Notice, PageHeader, useLoad } from '../ui';
import { AdminAreas, loadBusiness, RoleNames, type BusinessView } from './Business';
import { InviteUser } from './InviteUser';
import { Teams } from './Teams';

export const ROLE_NAMES = { owner: 'Owner', admin: 'Admin', user: 'User' } as const;

export function StatusBadge({ status }: { status: ManagedUser['status'] }) {
  if (status === 'active') return null;
  return <span class={`badge badge--${status}`}>{status === 'invited' ? 'Invited' : 'Suspended'}</span>;
}

/** People, and what their roles are called and may change. */
export function People({ team }: { /** A team to open over the Teams tab, or "new". */ team?: string | undefined } = {}) {
  const { session } = useSession();
  const [loaded] = useLoad(loadBusiness);
  const [view, setView] = useState<BusinessView | null>(null);
  useEffect(() => {
    if (loaded.state === 'ready') setView(loaded.data);
  }, [loaded]);
  // Adding someone is a box over the list, at /people/new so links can open it.
  const adding = usePath() === '/people/new';
  const [added, setAdded] = useState<(ManagedUser & { email_problem: string | null }) | null>(null);
  const tabs: Tab[] = [
    ['/people', 'People', () => <Users added={added} />],
    ['/people/teams', 'Teams', () => <Teams open={team} />],
    ['/people/roles', 'Role names', () => <Loading result={loaded}>{() => view && <RoleNames view={view} setView={setView} />}</Loading>],
  ];
  if (session.user.role === 'owner')
    tabs.push(['/people/admins', 'What admins can change', () => <Loading result={loaded}>{() => view && <AdminAreas view={view} setView={setView} />}</Loading>]);
  return (
    <>
      <PageHeader title="People" actions={<Link href="/people/new" class="btn btn--primary">Add someone</Link>} />
      <Tabs label="People" tabs={tabs} />
      {adding && (
        <Modal title="Add someone" intro="They'll get an email with a link to choose a password." onClose={() => navigate('/people')}>
          <InviteUser onDone={(user) => { setAdded(user); navigate('/people', { replace: true }); }} />
        </Modal>
      )}
    </>
  );
}

/** Everyone in the account, the apps each can open, and anyone waiting for help getting back in. */
function Users({ added }: { added: (ManagedUser & { email_problem: string | null }) | null }) {
  const { session } = useSession();
  const [data, reload] = useLoad(() =>
    Promise.all([
      api<{ data: ManagedUser[] }>('/users'),
      api<{ data: App[] }>('/apps'),
      api<{ data: RecoveryRequest[] }>('/recovery-requests'),
    ]),
  );

  useEffect(() => {
    if (added) reload();
  }, [added]);

  return (
    <>
      <Loading result={data}>
        {() => {
          if (data.state !== 'ready') return null;
          const [users, apps, recovery] = data.data;
          const appNames = Object.fromEntries(apps.data.map((a) => [a.slug, a]));
          return (
            <>
              {added && (
                <Notice tone={added.email_problem ? 'error' : 'success'}>
                  {added.email_problem
                    ? `${added.name || added.email} is added, but the invite couldn't be emailed. Check Settings, Email, then open them to send it again.`
                    : `${added.name || added.email} is added, and their invite is on its way.`}
                </Notice>
              )}
              {session.mode === 'hosted' && <SupportAccess />}
              {recovery.data.map((r) => (
                <RecoveryNotice key={r.id} request={r} onDone={reload} />
              ))}
              <Pages items={newestFirst(users.data, added?.id)} row={64}>{(shown) => (
              <table class="table">
                <thead>
                  <tr>
                    <th>Person</th>
                    <th>Account role</th>
                    <th>Apps</th>
                    <th>Last signed in</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((u) => (
                    <tr key={u.id} class={u.id === added?.id ? 'is-new' : undefined}>
                      <td>
                        <Link href={`/people/${u.id}`} class="row-link">
                          <strong>{u.name || u.email}</strong>
                        </Link>
                        <StatusBadge status={u.status} />
                        {u.name && <div class="muted small">{u.email}</div>}
                        {u.moved_from.length > 0 && (
                          <div class="small">
                            Moved from {u.moved_from.join(' and ')}: still to choose a password
                          </div>
                        )}
                      </td>
                      <td>{ROLE_NAMES[u.role]}</td>
                      <td>
                        <span class="app-row">
                          {Object.entries(u.grants).map(([slug, role]) => {
                            const app = appNames[slug];
                            const tip = `${app?.name ?? slug}: ${app?.roles.find((r) => r.id === role)?.name ?? role}`;
                            return (
                              <span key={slug} class="has-tip" tabIndex={0} role="img" aria-label={tip} data-tip={tip}>
                                <AppIcon slug={slug} name={app?.name ?? slug} icon={app?.icon} size="small" />
                              </span>
                            );
                          })}
                        </span>
                        {!Object.keys(u.grants).length && <span class="muted small">None</span>}
                      </td>
                      <td class="muted small">{formatDate(u.last_login_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              )}</Pages>
            </>
          );
        }}
      </Loading>
    </>
  );
}

/** Someone just added goes to the top, so they're seen. */
function newestFirst(users: ManagedUser[], id?: string): ManagedUser[] {
  return [...users.filter((u) => u.id === id), ...users.filter((u) => u.id !== id)];
}

function RecoveryNotice({ request, onDone }: { request: RecoveryRequest; onDone: () => void }) {
  const { session } = useSession();
  const [link, setLink] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const act = (what: 'approve' | 'decline') => {
    setBusy(true);
    setError(null);
    api<{ link: string } | undefined>(`/recovery-requests/${request.id}/${what}`, 'POST')
      .then((r) => (r ? setLink(r.link) : onDone()))
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };
  const who = request.name || request.email;
  return (
    <Notice tone={link ? 'success' : 'info'}>
      {link ? (
        <div class="stack">
          <p>
            Give {who} this link in person or by phone, not by email. It works once, within 24 hours, and lets
            them choose a new password.
          </p>
          <CopyText text={link} />
          <div>
            <Button onClick={onDone}>Done</Button>
          </div>
        </div>
      ) : (
        <div class="notice__row">
          <span>
            <strong>{who}</strong> can't get into their email and asked for help signing in ({formatDate(request.requested_at)}).
            {request.user_id === session.user.id && ' Someone else needs to approve this.'}
          </span>
          <span class="row-actions">
            <Button variant="primary" busy={busy} onClick={() => act('approve')}>
              Make a reset link
            </Button>
            <Button busy={busy} onClick={() => act('decline')}>
              Decline
            </Button>
          </span>
        </div>
      )}
      {error && <p class="field__error small">{error}</p>}
    </Notice>
  );
}

/** For owners: let Studio Apps support in as an admin, and take that away again. On People when
 * hosted; on Server when self-hosted, where `always` says so when the server doesn't offer it. */
export function SupportAccess({ always = false }: { always?: boolean }) {
  const { session } = useSession();
  const [state, reload] = useLoad(() =>
    session.user.role === 'owner'
      ? api<{ email: string; enabled: boolean; status: string | null }>('/support').catch(() => null)
      : Promise.resolve(null),
  );
  const [busy, setBusy] = useState(false);
  if (state.state !== 'ready') return null;
  if (!state.data)
    return always ? <p class="muted small">Studio Apps support isn't set up on this server (STUDIOHUB_SUPPORT_EMAIL).</p> : null;
  const s = state.data;
  const toggle = () => {
    setBusy(true);
    void api('/support', s.enabled ? 'DELETE' : 'POST').finally(() => {
      setBusy(false);
      reload();
    });
  };
  return (
    <Notice tone="info">
      <div class="notice__row">
        <span>
          {s.enabled
            ? `Studio Apps support (${s.email}) can help as an admin${s.status === 'invited' ? ' once they accept' : ''}.`
            : 'Need a hand? Let Studio Apps support in as an admin. You can take that away again at any time.'}
        </span>
        <Button busy={busy} onClick={toggle}>
          {s.enabled ? 'Remove support access' : 'Let support in'}
        </Button>
      </div>
    </Notice>
  );
}
