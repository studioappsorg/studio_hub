/**
 * Talking to the StudioHub API from the browser.
 *
 * The session cookie travels automatically. Every change also carries the
 * session's CSRF token, which the server checks so other websites can't act
 * on the user's behalf. Errors arrive as RFC 9457 problem details and are
 * thrown as ApiError.
 */

import type { Look } from './look';

export interface FieldError {
  location: string;
  message: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly type: string;
  readonly detail: string | undefined;
  readonly errors: FieldError[];
  /** Everything that stops an automation saving, in words for the owner. */
  readonly problems: string[];
  /** {app slug: {field key: why}} when an app turned down what was chosen for it (invite options). */
  readonly appProblems: Record<string, Record<string, string>>;

  constructor(status: number, body: Record<string, unknown> | null) {
    super(String(body?.title ?? `Request failed (${status})`));
    this.status = status;
    this.type = String(body?.type ?? '');
    this.detail = typeof body?.detail === 'string' ? body.detail : undefined;
    this.errors = Array.isArray(body?.errors) ? (body.errors as FieldError[]) : [];
    this.problems = Array.isArray(body?.problems) ? (body.problems as unknown[]).map(String) : [];
    const byApp = body?.problems;
    this.appProblems =
      byApp && typeof byApp === 'object' && !Array.isArray(byApp)
        ? (byApp as Record<string, Record<string, string>>)
        : {};
  }

  /** One line suitable for showing to a person. */
  get summary(): string {
    if (this.errors.length) return this.errors.map((e) => e.message).join(' ');
    return this.detail ? `${this.message}. ${this.detail}` : this.message;
  }
}

let csrfToken: string | null = null;
let onSignedOut: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** Called when the server says the session has ended (expired, or logged out elsewhere). */
export function onSessionEnded(handler: () => void): void {
  onSignedOut = handler;
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

export async function api<T>(path: string, method: Method = 'GET', body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken;

  const response = await fetch(`/_hub${path}`, {
    method,
    headers,
    credentials: 'same-origin',
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 204) return undefined as T;

  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const problem = (data && typeof data === 'object' ? data : null) as Record<string, unknown> | null;
    if (response.status === 401 && !['/login', '/setup', '/session'].includes(path)) onSignedOut?.();
    throw new ApiError(response.status, problem);
  }
  return data as T;
}

/** Send a file as the request body, with its own Content-Type (logo uploads). */
export async function upload<T>(path: string, file: File): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json', 'Content-Type': file.type };
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  const response = await fetch(`/_hub${path}`, { method: 'POST', headers, credentials: 'same-origin', body: file });
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, (data && typeof data === 'object' ? data : null) as Record<string, unknown> | null);
  return data as T;
}

// ---------------------------------------------------------------------------
// Shapes returned by the API (the parts the app uses)

export type Role = 'owner' | 'admin' | 'user';

export interface User {
  id: string;
  email: string;
  name: string;
  status: 'invited' | 'active' | 'suspended';
  role: Role;
  created_at: string;
  last_login_at: string | null;
}

export interface Account {
  id: string;
  username: string;
  display_name: string;
  plan: string;
  delete_after: string | null;
}

export interface Backup {
  id: string;
  kind: 'scheduled' | 'manual' | 'before-restore';
  bytes: number;
  offsite: string;
  created_at: string;
}

export interface SessionInfo {
  mode: 'hosted' | 'self-hosted';
  signup: boolean;
  setup_required: boolean;
  account: Account | null;
  user: User | null;
  csrf_token: string | null;
  /** The owner's name or email, for "Ask …" on things only they can change. Signed in only. */
  owner_name?: string | null;
  /** How they like things to look; null for the standard look. Signed in only. */
  look?: Look | null;
}

/** A signed-in session: everything present. */
export interface Session {
  mode: 'hosted' | 'self-hosted';
  account: Account;
  user: User;
  csrf_token: string;
  owner_name: string | null;
}

/** One thing needing attention, from /me/attention. */
export interface AttentionItem {
  key: string;
  tone: 'danger' | 'warning' | 'accent';
  title: string;
  detail: string;
  href: string;
  /** Set for an app's own item: its link opens the app, not a hub screen. */
  app?: string;
  count?: number;
}

export interface ChecklistStep {
  key: string;
  label: string;
  href: string;
  done: boolean;
}

export interface Attention {
  items: AttentionItem[];
  checklist: ChecklistStep[];
}

export interface AppTile {
  slug: string;
  name: string;
  path: string;
  icon: string | null;
  role: string;
}

export interface Figure {
  id: string;
  label: string;
  format: string;
  value: number | null;
  text: string | null;
  link: string;
}

export interface HomeTile extends AppTile {
  figures: Figure[];
  available: { id: string; label: string }[];
  chosen: string[];
  unavailable: boolean;
}

export interface ActivityItem {
  at: string;
  app: string;
  app_name: string;
  text: string;
  link: string;
}

export interface HomeView {
  tiles: HomeTile[];
  attention: Attention;
  activity: ActivityItem[];
}

export interface AppRole {
  id: string;
  name: string;
}

export interface App {
  id: string;
  slug: string;
  name: string;
  version: string;
  path: string;
  icon: string | null;
  roles: AppRole[];
  default_role: string;
  /** It asks for more in the Add someone box (Inbox: the mailbox address). */
  invite_options?: boolean;
  sync?: { waiting: number; failed: number; last_error: string | null; last_heard_at: string | null };
}

/** A user as an owner or admin sees them, with {app slug: role} for each app they can open. */
/** A group of people given the same apps (F8). */
export interface Team {
  id: string;
  name: string;
  description: string;
  people: Array<{ id: string; name: string; email: string }>;
  apps: Array<{ slug: string; name: string; role: string; role_name: string }>;
  created_at: string;
  updated_at: string;
}

/** Where one of a person's roles comes from: given directly, or from a team. */
export interface GrantSource {
  role: string;
  from: 'direct' | 'team';
  team?: { id: string; name: string };
}

export interface ManagedUser extends User {
  grants: Record<string, string>;
  /** Where each app's role comes from, by app slug (F8). */
  grant_sources?: Record<string, GrantSource[]>;
  teams?: Array<{ id: string; name: string }>;
  /** Apps whose own login they had, while they still haven't chosen a StudioHub password. */
  moved_from: string[];
}

export interface RecoveryRequest {
  id: string;
  requested_at: string;
  user_id: string;
  email: string;
  name: string;
}

export interface LinkInfo {
  purpose: 'invite' | 'reset';
  email: string;
  name: string;
  account: string;
}

export interface CatalogEntry {
  slug: string;
  name: string;
  description: string;
  version: string;
  installed: boolean;
  installed_version: string | null;
  update_available: boolean;
  /** Installed, but the catalog no longer lists it (it can only be removed). */
  retired?: boolean;
}

export interface CatalogList {
  data: CatalogEntry[];
  /** The hub fetches the catalog from a web address, so it can check for new versions. */
  refreshable: boolean;
}

/** This StudioHub's version, the newest one in the catalog, and how it updates. */
export interface HubStatus {
  version: string;
  latest: string | null;
  notes: string;
  update_available: boolean;
  updates: 'notify' | 'auto';
  /** An update is waiting or under way. */
  busy: boolean;
}

export interface InstallJob {
  id: string;
  type: 'install_app' | 'update_app' | 'remove_app' | 'update_hub' | 'reload_routes';
  slug: string;
  status: 'pending' | 'running' | 'done' | 'failed';
  log: string;
  created_at: string;
  finished_at: string | null;
}

/** One entry in History. */
export interface HistoryEntry {
  id: string;
  at: string;
  actor: { type: 'user' | 'support' | 'app' | 'system' | 'automation'; id: string | null; name: string };
  kind: string;
  action: string;
  summary: string;
  device: string;
  ip: string;
}

/** A device someone is signed in on. */
export interface Device {
  id: string;
  device: string;
  ip: string;
  first_seen: string;
  last_seen: string;
  current: boolean;
}

// ---------------------------------------------------------------------------
// Automations (design §6)

export type ConditionOp =
  | 'equals' | 'not_equals' | 'contains' | 'not_contains' | 'is_empty' | 'is_not_empty' | 'greater_than' | 'less_than';

export interface Condition {
  field: string;
  op: ConditionOp;
  value?: unknown;
}

export interface AutomationStep {
  name: string;
  app: string;
  action: string;
  input: Record<string, unknown>;
}

/** What's sent to save or try an automation. */
export interface AutomationDraft {
  name: string;
  trigger: { app: string; event: string; conditions: Condition[] };
  steps: AutomationStep[];
  status: 'on' | 'paused';
}

export interface Automation extends AutomationDraft {
  id: string;
  author: string | null;
  recipe: string | null;
  created_at: string;
  updated_at: string;
  last_run: { status: RunStatus; at: string } | null;
}

/** A ready-made automation (design §6.5). */
export interface Recipe {
  id: string;
  name: string;
  summary: string;
  apps: string[];
  available: boolean;
  why_not: string | null;
  asks: Array<{ key: string; label: string; hint: string }>;
  many: boolean;
  automations: Array<{ id: string; name: string; status: 'on' | 'paused' }>;
}

/** An app's own link that does a recipe's job. */
export interface RecipeLink {
  app: string;
  app_name: string;
  id: string;
  name: string;
}

export interface RecipePreview {
  automation: AutomationDraft;
  try: TryResult;
  links: RecipeLink[];
}

export interface SavedRecipe extends SavedAutomation {
  links: RecipeLink[];
  problems: string[];
}

/** Saving returns webhook steps' new secrets, by step name, this once only. */
export interface SavedAutomation extends Automation {
  secrets: Record<string, string>;
}

export type RunStatus = 'queued' | 'running' | 'done' | 'failed' | 'stopped';

/** A JSON Schema, as far as the editor reads one. */
export interface Schema {
  type?: string | string[];
  properties?: Record<string, Schema>;
  required?: string[];
  items?: Schema;
  enum?: unknown[];
  format?: string;
  description?: string;
  title?: string;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
}

export interface CatalogEvent {
  type: string;
  summary: string;
  example: Record<string, unknown>;
  allowed: boolean;
}

export interface CatalogAction {
  id: string;
  name: string;
  summary?: string;
  input: Schema;
  returns: string[];
  allowed: boolean;
}

export interface CatalogApp {
  slug: string;
  name: string;
  icon: string | null;
  role: string | null;
  events: CatalogEvent[];
  actions: CatalogAction[];
}

export interface AutomationCatalog {
  apps: CatalogApp[];
  conditions: ConditionOp[];
  filters: string[];
  limits: { steps: number; depth: number; runs_per_hour: number; wait_days: number };
}

/** What an automation would do with its event's example, without doing it. */
export interface TryResult {
  example: boolean;
  event: { id: string; type: string; app: string; occurred_at: string; data: Record<string, unknown> };
  conditions: Array<Condition & { actual: unknown; holds: boolean }>;
  runs: boolean;
  steps: Array<{
    position: number;
    name: string;
    app: string;
    action: string;
    action_name: string;
    input: Record<string, unknown> | null;
    error: string | null;
  }>;
  problems: string[];
}

/** Something an app asks for when someone's invited (GET /users/invite-options/{slug}). */
export interface InviteField {
  key: string;
  label: string;
  type: 'address' | 'number' | 'text';
  value?: string | number;
  hint?: string;
  /** address: the domain chosen at first, and the ones to choose from. */
  domain?: string;
  domains?: string[];
  min?: number;
  max?: number;
}
