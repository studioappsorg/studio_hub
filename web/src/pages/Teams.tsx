import { useState } from 'preact/hooks';
import { api, type App, type ManagedUser, type Team } from '../api';
import { Modal } from '../modal';
import { Link, navigate } from '../router';
import { Button, Checkbox, describe, EmptyState, Field, Loading, Notice, useLoad } from '../ui';
import { AppAccess } from './AppAccess';

/** People › Teams: give a group of people the same apps in one go (F8). `open` is a team's id, or
 * "new", to change in a box over the list. */
export function Teams({ open }: { open?: string | undefined }) {
  const [data, reload] = useLoad(() =>
    Promise.all([
      api<{ data: Team[] }>('/teams'),
      api<{ data: ManagedUser[] }>('/users'),
      api<{ data: App[] }>('/apps'),
    ]),
  );
  const [done, setDone] = useState<string | null>(null);
  return (
    <>
      <div class="row-actions row-actions--left">
        <Link href="/people/teams/new" class="btn btn--primary">Make a team</Link>
      </div>
      {done && <Notice tone="success">{done}</Notice>}
      <Loading result={data}>
        {() => {
          if (data.state !== 'ready') return null;
          const [list, people, apps] = data.data;
          const editing = open === 'new' ? null : list.data.find((t) => t.id === open);
          return (
            <>
              {list.data.length === 0 ? (
                <EmptyState title="No teams yet" action={<Link href="/people/teams/new" class="btn">Make a team</Link>}>
                  <p class="muted">
                    A team gives everyone in it the same apps. For example, an Accounts team that can open Ledger as a
                    bookkeeper. Adding someone to the team gives them its apps straight away.
                  </p>
                </EmptyState>
              ) : (
                <ul class="team-list">
                  {list.data.map((t) => (
                    <li key={t.id} class="team-row">
                      <Link href={`/people/teams/${t.id}`} class="team-row__name">{t.name}</Link>
                      {t.description && <p class="muted small">{t.description}</p>}
                      <p class="small">
                        {t.people.length} {t.people.length === 1 ? 'person' : 'people'}
                        {' · '}
                        {t.apps.length ? t.apps.map((a) => `${a.name} (${a.role_name})`).join(', ') : 'No apps yet'}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
              {open && (open === 'new' || editing) && (
                <TeamEditor
                  key={open}
                  team={editing ?? null}
                  people={people.data}
                  apps={apps.data}
                  onClose={(words) => {
                    if (words) {
                      setDone(words);
                      reload();
                    }
                    navigate('/people/teams');
                  }}
                />
              )}
            </>
          );
        }}
      </Loading>
    </>
  );
}

function TeamEditor({ team, people, apps, onClose }: {
  team: Team | null;
  people: ManagedUser[];
  apps: App[];
  onClose: (words?: string) => void;
}) {
  const [name, setName] = useState(team?.name ?? '');
  const [description, setDescription] = useState(team?.description ?? '');
  const [members, setMembers] = useState<Set<string>>(new Set(team?.people.map((p) => p.id) ?? []));
  const [grants, setGrants] = useState<Record<string, string>>(
    Object.fromEntries((team?.apps ?? []).map((a) => [a.slug, a.role])),
  );
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const saved = team
        ? await api<Team>(`/teams/${team.id}`, 'PUT', { name, description })
        : await api<Team>('/teams', 'POST', { name, description });
      const before = Object.fromEntries((team?.apps ?? []).map((a) => [a.slug, a.role]));
      for (const [slug, role] of Object.entries(grants)) {
        if (before[slug] !== role) await api(`/teams/${saved.id}/apps/${slug}`, 'PUT', { role });
      }
      for (const slug of Object.keys(before)) {
        if (!grants[slug]) await api(`/teams/${saved.id}/apps/${slug}`, 'DELETE');
      }
      await api(`/teams/${saved.id}/people`, 'PUT', { people: [...members] });
      onClose(team ? `${name} is saved. Everyone in it has its apps.` : `${name} is made.`);
    } catch (e: unknown) {
      setError(describe(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={team ? team.name : 'Make a team'} intro="Everyone in the team can open its apps, with at least the team's role." onClose={() => onClose()}>
      <form class="form modal__body" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        {error && <Notice tone="error">{error}</Notice>}
        <div class="form-grid">
          <Field label="Name" value={name} onValue={setName} required />
          <Field label="What it's for" value={description} onValue={setDescription} hint="Optional" />
        </div>
        <h2 class="card__title">Apps the team can open</h2>
        <AppAccess
          apps={apps}
          grants={grants}
          onChange={(slug, role) =>
            setGrants((g) => {
              const next = { ...g };
              if (role) next[slug] = role;
              else delete next[slug];
              return next;
            })
          }
        />
        <p class="muted small">Someone in two teams, or with an app given to them directly as well, gets the higher role.</p>
        <h2 class="card__title">People in the team</h2>
        <div class="team-people">
          {people.map((p) => (
            <Checkbox
              key={p.id}
              label={p.name || p.email}
              hint={p.name ? p.email : undefined}
              checked={members.has(p.id)}
              onChecked={(on) => {
                const next = new Set(members);
                if (on) next.add(p.id);
                else next.delete(p.id);
                setMembers(next);
              }}
            />
          ))}
        </div>
        <div class="row-actions row-actions--left">
          <Button type="submit" variant="primary" busy={busy} disabled={!name.trim()}>Save</Button>
          {team && !deleting && <Button variant="danger" onClick={() => setDeleting(true)}>Delete the team</Button>}
          {team && deleting && (
            <>
              <span class="small">Everyone in it keeps only the apps they have directly or from other teams.</span>
              <Button
                variant="danger"
                busy={busy}
                onClick={() =>
                  api(`/teams/${team.id}`, 'DELETE')
                    .then(() => onClose(`${team.name} is deleted.`))
                    .catch((e: unknown) => setError(describe(e)))
                }
              >
                Delete it
              </Button>
              <Button onClick={() => setDeleting(false)}>Keep it</Button>
            </>
          )}
        </div>
      </form>
    </Modal>
  );
}
