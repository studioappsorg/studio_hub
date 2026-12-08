/** The toolbar across the top of every signed-in screen (design §3.3). */

import { Brand, Menu, MenuAction, MenuLink, PanelButtons, Toolbar, type ToolbarItem } from '@studioapps/ui';
import { navigate } from './router';
import { useSession } from './session';

export function HubBrand({ link = false }: { link?: boolean }) {
  return <Brand name="Studio" accent="Hub" href={link ? '/' : undefined} />;
}

/** Sections this person can use. No menus within menus: each section's parts are its tabs. */
export function sections(role: string, counts: Record<string, number> = {}): ToolbarItem[] {
  const admin = role === 'owner' || role === 'admin';
  const items: ToolbarItem[] = [{ href: '/', label: 'Home' }];
  if (!admin) return items;
  items.push({ href: '/people', label: 'People', count: counts['/people'] });
  items.push({ href: '/apps', label: 'Apps', count: counts['/apps'] });
  items.push({ href: '/automations', label: 'Automations', count: (counts['/automations'] ?? 0) + (counts['/automations/runs?status=failed'] ?? 0) || undefined });
  items.push({ href: '/business', label: 'Business', count: counts['/business/joining'] });
  items.push({ href: '/settings', label: 'Settings', count: (counts['/settings/sent'] ?? 0) + (counts['/settings/backups'] ?? 0) || undefined });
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
  const who = session.user.name || session.user.email;
  return (
    <Toolbar
      brand={<HubBrand link />}
      path={path}
      items={sections(session.user.role, counts)}
      end={
        <>
          <SearchButton />
          <PanelButtons />
          <Menu label={<span class="app-bar__who">{who}</span>} align="right" path={path}>
            <MenuLink href="/me" label="Your account" />
            <MenuAction label="Sign out" onClick={() => void signOut().then(() => navigate('/', { replace: true }))} />
          </Menu>
        </>
      }
    />
  );
}
