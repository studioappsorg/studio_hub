/** The toolbar across the top of every signed-in screen (design §3.3). */

import { Brand, PanelButtons, Toolbar, type ToolbarItem } from '@studioapps/ui';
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

/** Search, Appearance, your account and Sign out are in the bar above this, as they are in every app. */
export function AppBar({ path, counts }: { path: string; counts: Record<string, number> }) {
  const { session } = useSession();
  return (
    <Toolbar
      brand={<HubBrand link />}
      path={path}
      items={sections(session.user.role, counts)}
      end={<PanelButtons />}
    />
  );
}
