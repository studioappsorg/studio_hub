/** The toolbar across the top of every signed-in screen (design §3.3). */

import {
  Brand, Menu, MenuAction, MenuLink, PanelButtons, settingsItem, Toolbar, useTheme, type ToolbarItem,
} from '@studioapps/ui';
import { look, saveLook, useLook } from './look';
import { navigate } from './router';
import { useSession } from './session';

export function HubBrand({ link = false }: { link?: boolean }) {
  return <Brand name="Studio" accent="Hub" href={link ? '/' : undefined} />;
}

/** Sections this person can use. Sections not built yet aren't shown at all. */
export function sections(role: string, hosted: boolean, owner: string | null, counts: Record<string, number> = {}): ToolbarItem[] {
  const admin = role === 'owner' || role === 'admin';
  const items: ToolbarItem[] = [{ href: '/', label: 'Home' }];
  if (!admin) return items;
  items.push({
    label: 'Business',
    menu: [
      { href: '/business', label: 'Details', hint: 'Name, logo, country and tax', count: counts['/business/joining'] },
      { href: '/business/sending', label: 'Sending email', hint: 'How your apps send email', count: counts['/business/sending'] },
      { href: '/business/roles', label: 'Role names', hint: 'What each role is called' },
    ],
  });
  items.push({ href: '/people', label: 'People', count: counts['/people'] });
  items.push({ href: '/apps', label: 'Apps', count: counts['/apps'] });
  items.push({ href: '/automations', label: 'Automations', count: (counts['/automations'] ?? 0) + (counts['/automations/runs?status=failed'] ?? 0) || undefined });
  items.push({ href: '/history', label: 'History' });
  if (hosted) {
    items.push({ href: '/backups', label: 'Backups', count: counts['/backups'] });
  } else {
    items.push({
      label: 'Server',
      menu: [
        { ...settingsItem('/server', role === 'owner', owner, 'Overview'), hint: 'Everything about this server at a glance' },
        { ...settingsItem('/server/email', role === 'owner', owner, 'Email'), hint: 'The mail server for invites and resets' },
        { href: '/backups', label: 'Backups', hint: 'Every day, or now', count: counts['/backups'] },
        { ...settingsItem('/server/updates', role === 'owner', owner, 'Updates'), hint: 'What updates itself, and when' },
        { ...settingsItem('/server/domain', role === 'owner', owner, 'Domain'), hint: 'The address of StudioHub and its apps' },
      ],
    });
  }
  return items;
}

declare global {
  interface Window {
    StudioHubSearch?: { open: (query?: string) => void; close: () => void; shortcut: string };
  }
}

/** Search everywhere (/_hub/search.js, the same box the bar opens inside every app). */
function SearchButton() {
  const shortcut = typeof window !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent) ? '⌘K' : 'Ctrl K';
  return (
    <button type="button" class="hub-search" title={`Search everything (${shortcut} or /)`}
            aria-keyshortcuts={shortcut === '⌘K' ? 'Meta+K /' : 'Control+K /'}
            onClick={() => window.StudioHubSearch?.open()}>
      <span class="hub-search__glass" aria-hidden="true" />
      <span class="hub-search__label">Search</span>
      <kbd class="hub-search__kbd">{shortcut}</kbd>
    </button>
  );
}

export function AppBar({ path, counts }: { path: string; counts: Record<string, number> }) {
  const { session, signOut } = useSession();
  const [standardTheme, setTheme] = useTheme();
  const mine = useLook();
  const theme = mine ? (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light') : standardTheme;
  const switchTheme = () => {
    const next = theme === 'dark' ? 'light' : 'dark';
    if (!mine) return setTheme(next);
    look()?.set({ ...mine, mode: next });
    void saveLook({ ...mine, mode: next }).catch(() => undefined);
  };
  const who = session.user.name || session.user.email;
  return (
    <Toolbar
      brand={<HubBrand link />}
      path={path}
      items={sections(session.user.role, session.mode === 'hosted', session.owner_name, counts)}
      end={
        <>
          <SearchButton />
          <PanelButtons />
          <Menu label={<span class="app-bar__who">{who} · {session.account.display_name}</span>} align="right" path={path}>
            <MenuLink href="/me" label="Your details" hint="Name and password" />
            <MenuLink href="/me/devices" label="Signed-in devices" hint="Where you're signed in" />
            <MenuLink href="/me/appearance" label="Appearance" hint="Colours, light or dark, and buttons" />
            <MenuAction
              label={theme === 'dark' ? 'Use the light theme' : 'Use the dark theme'}
              onClick={switchTheme}
            />
            <MenuAction label="Sign out" onClick={() => void signOut().then(() => navigate('/', { replace: true }))} />
          </Menu>
        </>
      }
    />
  );
}
