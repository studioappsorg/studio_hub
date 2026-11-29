import { Link } from '../router';
import { useSession } from '../session';
import { EmptyState } from '../ui';

/** Where the gateway sends someone who opened an app they haven't been given. */
export function NoAccess() {
  const { session } = useSession();
  const app = new URLSearchParams(location.search).get('app') || 'that app';
  const admin = session.user.role === 'owner' || session.user.role === 'admin';
  return (
    <EmptyState title={`You don't have access to ${app}`}>
      <p class="muted">
        {admin ? (
          <>
            You can give yourself access on <Link href={`/account/users/${session.user.id}`}>your page under People</Link>.
          </>
        ) : (
          `Ask the owner of ${session.account.display_name} or an admin to give you access.`
        )}
      </p>
      <p class="muted">
        <Link href="/">Back to your apps</Link>
      </p>
    </EmptyState>
  );
}
