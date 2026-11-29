import type { App } from '../api';
import { Select } from '../ui';

/** One row per app: "No access" or one of the app's own roles. */
export function AppAccess({
  apps,
  grants,
  onChange,
  disabled,
}: {
  apps: App[];
  grants: Record<string, string>;
  onChange: (slug: string, role: string | null) => void;
  disabled?: boolean;
}) {
  if (!apps.length) return <p class="muted small">No apps have been added to this account yet.</p>;
  return (
    <div class="access-grid">
      {apps.map((app) => (
        <fieldset key={app.slug} class="access-row" disabled={disabled}>
          <Select
            label={app.name}
            value={grants[app.slug] ?? ''}
            onValue={(v) => onChange(app.slug, v || null)}
            options={[['', 'No access'], ...app.roles.map((r): [string, string] => [r.id, r.name])]}
          />
        </fieldset>
      ))}
    </div>
  );
}
