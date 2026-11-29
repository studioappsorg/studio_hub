import { useEffect, useState } from 'preact/hooks';
import { api, onSessionEnded, setCsrfToken, type Session, type SessionInfo } from './api';
import { AppBar } from './nav';
import { Apps } from './pages/Apps';
import { Backups, DeletionBanner } from './pages/Backups';
import { Dashboard } from './pages/Dashboard';
import { EmailSettings } from './pages/EmailSettings';
import { InviteUser } from './pages/InviteUser';
import { Login } from './pages/Login';
import { Me } from './pages/Me';
import { NoAccess } from './pages/NoAccess';
import { NotFound } from './pages/NotFound';
import { ChoosePassword, Forgot } from './pages/Public';
import { Setup } from './pages/Setup';
import { NoSuchAccount, Signup } from './pages/Signup';
import { UserDetail } from './pages/UserDetail';
import { Users } from './pages/Users';
import { match, usePath } from './router';
import { SessionContext, useSession } from './session';
import { describe, Notice } from './ui';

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

  const signedIn = (session: Session) => {
    setCsrfToken(session.csrf_token);
    // Back to the app page that sent them here to sign in, if any.
    const next = appReturnPath();
    if (next) {
      location.assign(next);
      return;
    }
    setState({ kind: 'signed-in', session });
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
        <SessionContext.Provider value={{ session: state.session, signOut }}>
          <Shell />
        </SessionContext.Provider>
      );
    }
  }
}

function Shell() {
  const path = usePath();
  const { session } = useSession();
  const admin = session.user.role === 'owner' || session.user.role === 'admin';
  let page;
  if (path === '/') page = <Dashboard />;
  else if (path === '/me') page = <Me />;
  else if (path === '/no-access') page = <NoAccess />;
  else if (admin && path === '/account') page = <Users />;
  else if (admin && path === '/account/apps') page = <Apps />;
  else if (admin && path === '/account/backups') page = <Backups />;
  else if (session.user.role === 'owner' && path === '/account/email') page = <EmailSettings />;
  else if (admin && path === '/account/users/new') page = <InviteUser />;
  else if (admin && match('/account/users/:id', path)) page = <UserDetail id={match('/account/users/:id', path)!.id!} />;
  else page = <NotFound />;
  return (
    <div class="shell">
      <AppBar />
      <DeletionBanner />
      <main class="content">{page}</main>
    </div>
  );
}
