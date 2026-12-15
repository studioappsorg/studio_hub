import { Workspace } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, onSessionEnded, setCsrfToken, type Attention, type Session, type SessionInfo } from './api';
import { bar, BOXED, opener } from './bar';
import { AppBar } from './nav';
import { AboutThisScreen, countsBySection, NeedsAttention } from './panels';
import { Apps } from './pages/Apps';
import { DeletionBanner } from './pages/Backups';
import { Business } from './pages/Business';
import { Dashboard } from './pages/Dashboard';
import { Automations } from './pages/Automations';
import { Recipes } from './pages/Recipes';
import { Login } from './pages/Login';
import { Me } from './pages/Me';
import { NoAccess } from './pages/NoAccess';
import { NotFound } from './pages/NotFound';
import { ChoosePassword, Forgot } from './pages/Public';
import { Settings } from './pages/Settings';
import { Setup } from './pages/Setup';
import { NoSuchAccount, Signup } from './pages/Signup';
import { UserDetail } from './pages/UserDetail';
import { People } from './pages/Users';
import { match, navigate, usePath } from './router';
import { look } from './look';
import { SessionContext, useSession } from './session';
import { describe, Notice, useLoad } from './ui';

type State =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'setup' }
  | { kind: 'signup' }
  | { kind: 'no-account' }
  | { kind: 'signed-out'; info: SessionInfo }
  | { kind: 'signed-in'; session: Session };

/** The ?next= the gateway added when it sent someone to sign in: a path on this site only. */
function appReturnPath(): string | null {
  const next = new URLSearchParams(location.search).get('next');
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\') || next.startsWith('/_hub'))
    return null;
  return next;
}

/** Chooses between first-run setup, sign-in and the signed-in screens. */
export function App() {
  const [state, setState] = useState<State>({ kind: 'loading' });
  const path = usePath();

  const check = () =>
    api<SessionInfo>('/session')
      .then((info) => {
        setCsrfToken(info.csrf_token);
        if (info.user) look()?.sync(info.look ?? null);
        if (info.signup) setState({ kind: 'signup' });
        else if (info.setup_required) setState({ kind: 'setup' });
        else if (!info.account) setState({ kind: 'no-account' });
        else if (info.user && info.account && info.csrf_token)
          setState({ kind: 'signed-in', session: info as Session });
        else setState({ kind: 'signed-out', info });
      })
      .catch((e: unknown) => setState({ kind: 'error', message: describe(e) }));

  useEffect(() => {
    onSessionEnded(() => void check());
    void check();
  }, []);

  // The bar is for people who are signed in. In its box, signing in again is for the whole page.
  useEffect(() => {
    if (state.kind === 'loading' || state.kind === 'error') return;
    if (BOXED && state.kind !== 'signed-in') window.parent.location.reload();
    else if (state.kind === 'signed-in') bar()?.show();
    else bar()?.hide();
  }, [state.kind]);

  const signedIn = (session: Session) => {
    setCsrfToken(session.csrf_token);
    // Back to the app page that sent them here to sign in, if any.
    const next = appReturnPath();
    if (next) {
      location.assign(next);
      return;
    }
    // Ask again for the whole session (mode, owner), which sign-in's answer doesn't carry.
    void check();
  };

  // Links from emails work whether or not someone is signed in on this browser.
  const link = match('/invite/:token', path) ?? match('/reset/:token', path);
  if (link && state.kind !== 'loading' && state.kind !== 'error') return <ChoosePassword token={link.token!} onDone={signedIn} />;
  if ((path === '/forgot' || path === '/recover') && state.kind === 'signed-out')
    return <Forgot recover={path === '/recover'} />;

  switch (state.kind) {
    case 'loading':
      return null;
    case 'error':
      return (
        <main class="auth">
          <div class="card auth__card">
            <Notice tone="error">{state.message}</Notice>
          </div>
        </main>
      );
    case 'setup':
      return <Setup onDone={signedIn} />;
    case 'signup':
      return <Signup />;
    case 'no-account':
      return <NoSuchAccount />;
    case 'signed-out':
      return <Login account={state.info.account!} onDone={signedIn} />;
    case 'signed-in': {
      const signOut = async () => {
        await api('/logout', 'POST').catch(() => undefined);
        setCsrfToken(null);
        await check();
      };
      return (
        <SessionContext.Provider value={{ session: state.session, signOut, refresh: check }}>
          {BOXED ? <Boxed /> : <Shell />}
        </SessionContext.Provider>
      );
    }
  }
}

/** Where screens used to be: bookmarks and old emails still work. */
const MOVED: Array<[from: string, to: (params: Record<string, string>) => string]> = [
  ['/account', () => '/people'],
  ['/account/users/new', () => '/people/new'],
  ['/account/users/:id', (p) => `/people/${p.id}`],
  ['/account/apps', () => '/apps'],
  ['/account/backups', () => '/settings/backups'],
  ['/account/email', () => '/settings/email'],
  // Before 0.9
  ['/backups', () => '/settings/backups'],
  ['/history', () => '/settings/history'],
  ['/business/sending', () => '/settings/email'],
  ['/business/roles', () => '/people/roles'],
  ['/server', () => '/settings'],
  ['/server/:tab', (p) => `/settings/${p.tab}`],
];

export function movedTo(path: string): string | null {
  for (const [from, to] of MOVED) {
    const params = from === path ? {} : match(from, path);
    if (params) return to(params);
  }
  return null;
}

/** How often the left panel checks again for things needing attention. */
const ATTENTION_EVERY_MS = 60_000;

/** Your account or Appearance, in the bar's box over an app. */
function Boxed() {
  useEffect(() => {
    const escape = (e: KeyboardEvent) => e.key === 'Escape' && opener()?.close();
    document.addEventListener('keydown', escape);
    const drawn = requestAnimationFrame(() => opener()?.ready());
    return () => {
      document.removeEventListener('keydown', escape);
      cancelAnimationFrame(drawn);
    };
  }, []);
  return <main class="content boxed" id="main"><Me /></main>;
}

function Shell() {
  const path = usePath();
  const { session } = useSession();
  const role = session.user.role;
  const admin = role === 'owner' || role === 'admin';
  const [attention, reloadAttention] = useLoad(() => api<Attention>('/me/attention'));

  // Check again on every move between screens, and every minute.
  useEffect(() => reloadAttention(), [path]);
  useEffect(() => {
    const timer = setInterval(reloadAttention, ATTENTION_EVERY_MS);
    return () => clearInterval(timer);
  }, []);

  const moved = movedTo(path);
  useEffect(() => {
    if (moved) navigate(moved + location.search, { replace: true });
  }, [moved]);
  if (moved) return null;

  let page;
  const top = `/${path.split('/')[1]}`;
  const person = match('/people/:id', path);
  const automation = match('/automations/:id', path);
  const teamPage = match('/people/teams/:id', path);
  if (path === '/') page = <Dashboard />;
  else if (top === '/me') page = <Me />;
  else if (path === '/no-access') page = <NoAccess />;
  else if (admin && ['/people', '/people/new', '/people/roles', '/people/admins', '/people/teams'].includes(path)) page = <People />;
  else if (admin && teamPage) page = <People team={teamPage.id} />;
  else if (admin && person) page = <UserDetail id={person.id!} />;
  else if (admin && top === '/apps') page = <Apps />;
  // Run history (/automations/runs) is the next release; until then its links land on the list.
  else if (admin && (path === '/automations' || path === '/automations/runs')) page = <Automations />;
  else if (admin && path === '/automations/recipes') page = <Recipes />;
  else if (admin && (path === '/automations/new' || automation?.id?.startsWith('aut_'))) page = <Automations open={automation!.id} />;
  else if (admin && top === '/business') page = <Business />;
  else if (admin && top === '/settings') page = <Settings />;
  else page = <NotFound />;

  const items = attention.state === 'ready' ? attention.data.items.length : 0;
  return (
    <div class="shell">
      <AppBar path={path} counts={countsBySection(attention)} />
      <DeletionBanner />
      <Workspace
        left={{ title: 'Needs attention', count: items, body: <NeedsAttention attention={attention} onChanged={reloadAttention} /> }}
        right={{ title: 'How to', body: <AboutThisScreen path={path} /> }}
      >
        <main class="content" id="main" key={person && path !== '/people/new' && path !== '/people/roles' && path !== '/people/admins' ? path : top}><div class="content__page">{page}</div></main>
      </Workspace>
    </div>
  );
}
