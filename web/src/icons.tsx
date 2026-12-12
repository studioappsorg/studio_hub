/** Each app's icon, in the colour buttons are. Drawn here so every screen shows the same one. */

import type { ComponentChildren } from 'preact';

const ICONS: Record<string, ComponentChildren> = {
  // Campaign: a megaphone
  mail: <><path d="M4 10v4a1 1 0 0 0 1 1h3l9 4.5v-15L8 9H5a1 1 0 0 0-1 1Z" /><path d="M8 15l1.2 5h2.6l-1-3.7" /><path d="M20 10v4" /></>,
  // Ledger: a book of accounts
  ledger: <><path d="M6 3h12a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H6a1.5 1.5 0 0 1-1.5-1.5v-15A1.5 1.5 0 0 1 6 3Z" /><path d="M8.5 3v18" /><path d="M11.5 8H16M11.5 12H16M11.5 16h2.5" /></>,
  // Forms: a clipboard with ticks
  forms: <><rect x="5" y="4.5" width="14" height="17" rx="1.5" /><path d="M9 3h6v3H9z" /><path d="m8 11 1.2 1.2L11.5 10M8 16.5l1.2 1.2 2.3-2.2M14 11.5h2.5M14 17h2.5" /></>,
  // Bookings (formerly Timekeeper): a calendar with a clock
  bookings: <><path d="M20 10V6a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h5.5" /><path d="M4 9.5h16M8 3v3.5M16 3v3.5" /><circle cx="16.5" cy="16.5" r="4.5" /><path d="M16.5 14.3v2.4l1.6 1" /></>,
  timekeeper: <><path d="M20 10V6a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h5.5" /><path d="M4 9.5h16M8 3v3.5M16 3v3.5" /><circle cx="16.5" cy="16.5" r="4.5" /><path d="M16.5 14.3v2.4l1.6 1" /></>,
  // Pages: a web page
  pages: <><rect x="3.5" y="4.5" width="17" height="15" rx="1.5" /><path d="M3.5 8.5h17M6 6.5h.01M8.3 6.5h.01" /><path d="M6.5 11.5h5v5h-5zM14 12h3.5M14 16h3.5" /></>,
  // Contact: a person's card
  contact: <><rect x="3.5" y="5" width="17" height="14" rx="1.5" /><circle cx="9" cy="10.5" r="2" /><path d="M5.8 16c.4-1.8 1.6-2.7 3.2-2.7s2.8.9 3.2 2.7M15 10h3M15 14h3" /></>,
  // Members: a mortarboard
  members: <><path d="m12 5 9.5 4.5L12 14 2.5 9.500Z" /><path d="M6.500 11.500v4.200c1.500 1.500 3.400 2.300 5.500 2.300s4-.8 5.500-2.300v-4.200M21.500 9.500v5.500" /></>,
  // Groups: people together
  groups: <><circle cx="9" cy="8.500" r="3" /><path d="M3.500 18.500c.5-3.200 2.700-5 5.500-5s5 1.800 5.500 5" /><path d="M15.500 5.800a3 3 0 0 1 0 5.400M17 14c2 .6 3.200 2.200 3.500 4.500" /></>,
  // Inbox: an in-tray
  inbox: <><path d="M3.5 13.5 6 5.5h12l2.5 8V19a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1Z" /><path d="M3.5 13.5H8l1.5 2.5h5l1.5-2.5h4.5" /></>,
  // StudioHub: its apps
  hub: <><rect x="4" y="4" width="6.500" height="6.500" rx="1.500" /><rect x="13.500" y="4" width="6.500" height="6.500" rx="1.500" /><rect x="4" y="13.500" width="6.500" height="6.500" rx="1.500" /><rect x="13.500" y="13.500" width="6.500" height="6.500" rx="1.500" /></>,
  // A wait: an hourglass
  wait: <path d="M6.500 3.500h11M6.500 20.500h11M8 3.500v3.200c0 2.300 4 3.800 4 5.300s-4 3-4 5.300v3.200M16 3.500v3.200c0 2.300-4 3.800-4 5.300s4 3 4 5.300v3.200" />,
};

export function AppIcon({ slug, name, icon, size = 'normal' }: { slug: string; name: string; icon?: string | null | undefined; size?: 'small' | 'normal' | 'large' }) {
  const drawn = ICONS[slug];
  return (
    <span class={`app-icon app-icon--${size}`} aria-hidden="true">
      {drawn ? (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{drawn}</svg>
      ) : icon ? <img src={icon} alt="" /> : name.charAt(0).toUpperCase()}
    </span>
  );
}
