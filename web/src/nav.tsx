/** The bar across the top of every signed-in screen. */

import { navigate, Link } from './router';
import { useSession } from './session';
import { useTheme } from './theme';

export function Brand({ link = false }: { link?: boolean }) {
  const mark = (
    <>
      Studio<span class="brand__accent">Hub</span>
    </>
  );
  return link ? (
    <Link href="/" class="brand brand--link">
      {mark}
    </Link>
  ) : (
    <div class="brand">{mark}</div>
  );
}

export function AppBar() {
  const { session, signOut } = useSession();
  const [theme, setTheme] = useTheme();
  const admin = session.user.role === 'owner' || session.user.role === 'admin';
  const here = location.pathname;
  return (
    <header class="app-bar">
      <Brand link />
      <nav class="app-bar__nav" aria-label="Sections">
        <Link href="/" class={`app-bar__link${here === '/' ? ' is-active' : ''}`}>
          Apps
        </Link>
        {admin && (
          <Link href="/account" class={`app-bar__link${here.startsWith('/account') ? ' is-active' : ''}`}>
            Account
          </Link>
        )}
      </nav>
      <div class="app-bar__user">
        <Link href="/me" class={`app-bar__link app-bar__who${here === '/me' ? ' is-active' : ''}`}>
          {session.user.name || session.user.email} · {session.account.display_name}
        </Link>
        <button
          type="button"
          class="app-bar__link app-bar__button"
          aria-label={theme === 'dark' ? 'Use the light theme' : 'Use the dark theme'}
          onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
        >
          {theme === 'dark' ? 'Light' : 'Dark'}
        </button>
        <button
          type="button"
          class="app-bar__link app-bar__button"
          onClick={() => void signOut().then(() => navigate('/', { replace: true }))}
        >
          Sign out
        </button>
      </div>
    </header>
  );
}
