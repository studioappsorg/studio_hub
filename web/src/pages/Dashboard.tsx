import { api, type AppTile } from '../api';
import { Link } from '../router';
import { useSession } from '../session';
import { EmptyState, Loading, PageHeader, useLoad } from '../ui';

/** The apps this person can open. A plain link: each app is its own page under this address. */
export function Dashboard() {
  const { session } = useSession();
  const [apps] = useLoad(() => api<{ data: AppTile[] }>('/me/apps'));
  const admin = session.user.role === 'owner' || session.user.role === 'admin';
  const first = (session.user.name || session.user.email).split(/[\s@]/)[0];

  return (
    <>
      <PageHeader title={`Hello, ${first}`} intro={`Your apps at ${session.account.display_name}.`} />
      <Loading result={apps}>
        {() =>
          apps.state === 'ready' && apps.data.data.length ? (
            <ul class="app-grid">
              {apps.data.data.map((app) => (
                <li key={app.slug}>
                  <a class="app-tile card" href={app.path}>
                    {app.icon ? <img class="app-tile__icon" src={app.icon} alt="" /> : <span class="app-tile__icon" />}
                    <span class="app-tile__name">{app.name}</span>
                    <span class="muted small">{app.role}</span>
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              title="No apps yet"
              action={admin && (
                <Link href="/apps" class="btn btn--primary">
                  Add your first app
                </Link>
              )}
            >
              <p class="muted">
                {admin
                  ? 'Apps you add for your team will appear here.'
                  : "Your account owner hasn't given you any apps yet. Ask them to add you."}
              </p>
            </EmptyState>
          )
        }
      </Loading>
    </>
  );
}
