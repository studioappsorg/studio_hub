/** The signed-in person and account, available to every screen. */

import { createContext } from 'preact';
import { useContext } from 'preact/hooks';
import type { Session } from './api';

export interface SessionContextValue {
  session: Session;
  signOut: () => Promise<void>;
  /** Ask the server again who's signed in, after a name or email changes. */
  refresh: () => Promise<void>;
}

export const SessionContext = createContext<SessionContextValue | null>(null);

export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error('useSession() used outside a signed-in screen');
  return value;
}
