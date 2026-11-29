import { Link, usePath } from '../router';
import { useSession } from '../session';

/** People and Apps, the two halves of managing an account. */
export function AccountTabs() {
  const path = usePath();
  const { session } = useSession();
  const tab = (href: string, label: string, active: boolean) => (
    <Link href={href} class={`tab${active ? ' is-active' : ''}`} aria-current={active ? 'page' : undefined}>
      {label}
    </Link>
  );
  return (
    <nav class="tabs" aria-label="Account">
      {tab('/account', 'People', path === '/account' || path.startsWith('/account/users'))}
      {tab('/account/apps', 'Apps', path === '/account/apps')}
      {tab('/account/backups', 'Backups', path === '/account/backups')}
      {session.user.role === 'owner' && tab('/account/email', 'Email', path === '/account/email')}
    </nav>
  );
}
