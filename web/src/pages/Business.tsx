/**
 * Business: the details every app uses, entered once (design §5). One card per section, with
 * Sending email, Role names and Joining on their own screens. Owners change everything; admins
 * only what the owner allows. Apps that use a section get the change within seconds.
 */

import type { ComponentChildren } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { api, ApiError, upload as uploadFile } from '../api';
import { Link } from '../router';
import { useSession } from '../session';
import {
  Badge, Button, Card, Checkbox, EmptyState, Field, formatDate, Loading, LockedField, Notice, PageHeader, Select,
  TextArea, describe, useLoad,
} from '../ui';

// ---------------------------------------------------------------------------
// Shapes

type Value = Record<string, unknown>;

interface SectionView {
  label: string;
  value: Value;
  set: boolean;
  updated_at: string | null;
  can_edit: boolean;
  used_by: string[];
}

interface RoleApp {
  slug: string;
  name: string;
  roles: Array<{ id: string; name: string }>;
}

export interface BusinessView {
  version: number;
  sections: Record<string, SectionView>;
  admin_areas: Record<string, boolean>;
  role_apps: RoleApp[];
  sending_ready: boolean;
  relay_available: boolean;
  hosted: boolean;
  apps_sending: Array<{ slug: string; name: string; through_hub: boolean }>;
  offers: number;
}

const loadBusiness = () => api<BusinessView>('/account/settings');

// ---------------------------------------------------------------------------
// Nested values: "address.city"

function get(value: Value, path: string): unknown {
  return path.split('.').reduce<unknown>((node, part) => (node && typeof node === 'object' ? (node as Value)[part] : undefined), value);
}

function set(value: Value, path: string, item: unknown): Value {
  const [head, ...rest] = path.split('.');
  const copy: Value = { ...value };
  copy[head!] = rest.length ? set((value[head!] as Value) ?? {}, rest.join('.'), item) : item;
  return copy;
}

const text = (v: unknown) => (v === null || v === undefined ? '' : String(v));

function fieldErrors(error: unknown): Record<string, string> {
  const found: Record<string, string> = {};
  if (error instanceof ApiError) for (const e of error.errors) found[e.location] = e.message;
  return found;
}

// ---------------------------------------------------------------------------
// The tabs

function BusinessTabs({ view, here }: { view: BusinessView | null; here: string }) {
  const tabs: Array<[string, string]> = [
    ['/business', 'Details'],
    ['/business/sending', 'Sending email'],
    ['/business/roles', 'Role names'],
  ];
  if (view && view.offers > 0) tabs.push(['/business/joining', `From your apps (${view.offers})`]);
  return (
    <nav class="tabs" aria-label="Business">
      {tabs.map(([href, label]) => (
        <Link key={href} href={href} class={`tab${href === here ? ' is-active' : ''}`} aria-current={href === here ? 'page' : undefined}>
          {label}
        </Link>
      ))}
    </nav>
  );
}

function UsedBy({ apps }: { apps: string[] }) {
  return <p class="muted small">{apps.length ? `Used by ${apps.join(', ')}.` : 'No app uses this yet.'}</p>;
}

// ---------------------------------------------------------------------------
// A section's card: its fields, one Save

interface FieldSpec {
  path: string;
  label: string;
  kind?: 'text' | 'email' | 'url' | 'tel' | 'number' | 'password' | 'textarea' | 'check' | 'colour' | 'select';
  options?: Array<[string, string]>;
  hint?: string;
  placeholder?: string;
  list?: string;
  wide?: boolean;
}

function SectionCard({
  name, view, fields, title, intro, onSaved, extra, before,
}: {
  name: string; view: BusinessView; fields: FieldSpec[]; title: string; intro?: string;
  onSaved: (v: BusinessView) => void; extra?: (value: Value, change: (v: Value) => void) => ComponentChildren;
  before?: (value: Value, change: (v: Value) => void) => ComponentChildren;
}) {
  const section = view.sections[name]!;
  const [value, setValue] = useState<Value>(section.value);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState(false);
  useEffect(() => setValue(section.value), [view.version]);

  const save = (event: Event) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setErrors({});
    setSaved(false);
    api<BusinessView>(`/account/settings/${name}`, 'PUT', value)
      .then((next) => {
        setSaved(true);
        onSaved(next);
      })
      .catch((e: unknown) => {
        setErrors(fieldErrors(e));
        setError(describe(e));
      })
      .finally(() => setBusy(false));
  };

  const input = (f: FieldSpec) => {
    const current = get(value, f.path);
    const onValue = (v: unknown) => {
      setSaved(false);
      setValue(set(value, f.path, v));
    };
    const err = errors[f.path] ?? null;
    if (f.kind === 'check')
      return <Checkbox key={f.path} label={f.label} hint={f.hint} checked={Boolean(current)} onChecked={onValue} />;
    if (f.kind === 'textarea')
      return (
        <div key={f.path} class={f.wide ? 'span-2' : undefined}>
          <TextArea label={f.label} hint={err ?? f.hint} value={text(current)} onValue={onValue} />
        </div>
      );
    if (f.kind === 'select')
      return (
        <div key={f.path} class={f.wide ? 'span-2' : undefined}>
          <Select label={f.label} hint={err ?? f.hint} value={text(current)} onValue={onValue} options={f.options ?? []} />
        </div>
      );
    if (f.kind === 'colour')
      return (
        <div key={f.path} class="colour-field">
          <Field label={f.label} hint={f.hint} error={err} value={text(current)} onValue={onValue} placeholder="#2f7a68" />
          <input type="color" aria-label={`Pick ${f.label.toLowerCase()}`} value={text(current) || '#2f7a68'} onInput={(e) => onValue(e.currentTarget.value)} />
        </div>
      );
    return (
      <div key={f.path} class={f.wide ? 'span-2' : undefined}>
        <Field label={f.label} hint={f.hint} error={err} type={(f.kind as 'text' | undefined) ?? 'text'}
               value={text(current)} onValue={onValue} placeholder={f.placeholder} />
        {f.list && <datalist id={f.list} />}
      </div>
    );
  };

  return (
    <form class="card form" onSubmit={save} aria-labelledby={`sec-${name}`}>
      <div class="card__head">
        <h2 id={`sec-${name}`}>{title}</h2>
        {!section.set && <Badge tone="warning">Not filled in</Badge>}
      </div>
      {intro && <p class="muted">{intro}</p>}
      <LockedField lock={section.can_edit ? null : 'owner'}>
        {before?.(value, setValue)}
        <div class="form-grid">{fields.map(input)}</div>
        {extra?.(value, setValue)}
      </LockedField>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="row-actions row-actions--left">
        {section.can_edit && (
          <Button type="submit" variant="primary" busy={busy}>
            Save
          </Button>
        )}
        {saved && <span class="muted" role="status">Saved. Your apps have it within seconds.</span>}
      </div>
      <UsedBy apps={section.used_by} />
    </form>
  );
}

// ---------------------------------------------------------------------------
// Details: profile, branding, regional, tax, website

const COUNTRIES: Array<[string, string]> = [
  ['', 'Choose…'], ['AU', 'Australia'], ['NZ', 'New Zealand'], ['US', 'United States'], ['GB', 'United Kingdom'],
  ['CA', 'Canada'], ['IE', 'Ireland'], ['SG', 'Singapore'], ['ZA', 'South Africa'], ['IN', 'India'],
];

const ZONES: string[] = (() => {
  try {
    return (Intl as unknown as { supportedValuesOf: (k: string) => string[] }).supportedValuesOf('timeZone');
  } catch {
    return [];
  }
})();

export function Business() {
  const [loaded, reload] = useLoad(loadBusiness);
  const [view, setView] = useState<BusinessView | null>(null);
  useEffect(() => {
    if (loaded.state === 'ready') setView(loaded.data);
  }, [loaded]);

  return (
    <>
      <PageHeader title="Business" intro="Your business's details, entered once. Every app uses them: on invoices, emails, booking pages and forms." />
      <BusinessTabs view={view} here="/business" />
      <Loading result={loaded}>
        {() => view && <Details view={view} setView={setView} reload={reload} />}
      </Loading>
    </>
  );
}

function Details({ view, setView, reload }: { view: BusinessView; setView: (v: BusinessView) => void; reload: () => void }) {
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  return (
    <div class="stack">
      {view.offers > 0 && (
        <Notice tone="info" action={<Link href="/business/joining" class="btn btn--primary">Choose</Link>}>
          Your apps already had some of your details. Choose which to use for every app.
        </Notice>
      )}
      <SectionCard
        name="profile" view={view} onSaved={setView} title="Business details"
        intro="Shown on invoices, in email footers and on booking pages."
        fields={[
          { path: 'business_name', label: 'Business name', hint: 'Your legal name, as on your registration.' },
          { path: 'trading_name', label: 'Trading name', hint: 'What customers know you as, if different.' },
          { path: 'email', label: 'Email', kind: 'email' },
          { path: 'phone', label: 'Phone', kind: 'tel' },
          { path: 'website', label: 'Website', kind: 'url', placeholder: 'https://', wide: true },
          { path: 'address.line1', label: 'Street address', wide: true },
          { path: 'address.line2', label: 'Address line 2', wide: true },
          { path: 'address.city', label: 'Town or city' },
          { path: 'address.region', label: 'State or region' },
          { path: 'address.postcode', label: 'Postcode' },
          { path: 'address.country', label: 'Country', kind: 'select', options: COUNTRIES },
        ]}
      />
      <Branding view={view} setView={setView} />
      <SectionCard
        name="regional" view={view} onSaved={setView} title="Country, time and money"
        intro="How dates, money and your financial year show in every app."
        before={(value, change) => <CountryDefaults value={value} change={change} onTax={reload} />}
        fields={[
          { path: 'country', label: 'Country', kind: 'select', options: COUNTRIES },
          { path: 'time_zone', label: 'Time zone', list: 'zones', placeholder: 'Australia/Perth', hint: ZONES.length ? undefined : 'Like Australia/Perth' },
          { path: 'currency', label: 'Currency', placeholder: 'AUD' },
          { path: 'date_format', label: 'Dates', kind: 'select', options: [['', 'Choose…'], ['dmy', '31/12/2026'], ['mdy', '12/31/2026'], ['ymd', '2026-12-31']] },
          { path: 'week_starts', label: 'Weeks start on', kind: 'select', options: [['', 'Choose…'], ['monday', 'Monday'], ['sunday', 'Sunday'], ['saturday', 'Saturday']] },
          { path: 'financial_year_start', label: 'Financial year starts', placeholder: '07-01', hint: 'Month and day, like 07-01 for 1 July.' },
        ]}
      />
      <datalist id="zones">{ZONES.map((z) => <option key={z} value={z} />)}</datalist>
      <SectionCard
        name="tax" view={view} onSaved={setView} title="Tax"
        intro="Used on invoices and receipts."
        fields={[
          { path: 'registered', label: 'Registered for tax', kind: 'check', hint: 'Tick if you charge GST, VAT or sales tax.' },
          { path: 'tax_name', label: 'Tax name', placeholder: 'GST' },
          { path: 'default_rate', label: 'Usual rate (%)', kind: 'number' },
          { path: 'registration_label', label: 'Number called', placeholder: 'ABN' },
          { path: 'registration_number', label: 'Number' },
        ]}
      />
      <SectionCard
        name="website" view={view} onSaved={setView} title="Your website"
        intro="Lets forms and booking widgets on your own website talk to your apps."
        fields={[{ path: 'address', label: 'Website address', kind: 'url', placeholder: 'https://', wide: true }]}
        extra={(value, change) => (
          <TextArea
            label="Other addresses your site uses" hint="One per line, like https://shop.example.com"
            value={((value.origins as string[]) ?? []).join('\n')}
            onValue={(v) => change({ ...value, origins: v.split('\n').map((s) => s.trim()).filter(Boolean) })}
          />
        )}
      />
      {owner && <AdminAreas view={view} setView={setView} />}
    </div>
  );
}

function CountryDefaults({ value, change, onTax }: { value: Value; change: (v: Value) => void; onTax: () => void }) {
  const country = text(value.country);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  if (!country) return null;
  const fill = () => {
    setBusy(true);
    api<Record<string, Value>>(`/account/settings/defaults/${country}`)
      .then(async (found) => {
        if (!found.regional) {
          setNote("There aren't starting values for that country yet. Fill them in below.");
          return;
        }
        change({ ...value, ...found.regional });
        if (found.tax) {
          const current = await api<BusinessView>('/account/settings');
          if (!current.sections.tax!.set && current.sections.tax!.can_edit) {
            await api('/account/settings/tax', 'PUT', { ...current.sections.tax!.value, ...found.tax });
            onTax();
          }
        }
        setNote('Filled in. Check them, then Save.');
      })
      .catch((e: unknown) => setNote(describe(e)))
      .finally(() => setBusy(false));
  };
  return (
    <div class="row-actions row-actions--left">
      <Button busy={busy} onClick={fill}>Fill in the usual for {country}</Button>
      {note && <span class="muted" role="status">{note}</span>}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Branding, with logo uploads and previews

const BRAND_FILES: Array<[kind: string, label: string, hint: string]> = [
  ['logo_light', 'Logo', 'For white or light backgrounds. PNG or SVG works best.'],
  ['logo_dark', 'Logo for dark backgrounds', 'Optional. Light text or a white version.'],
  ['icon', 'Square icon', 'Optional. Used where there is only room for a small square.'],
];

function Branding({ view, setView }: { view: BusinessView; setView: (v: BusinessView) => void }) {
  const section = view.sections.branding!;
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const upload = (kind: string, file: File | undefined) => {
    if (!file) return;
    setBusy(kind);
    setError(null);
    uploadFile<BusinessView>(`/account/settings/branding/${kind}`, file)
      .then(setView)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(null));
  };
  const remove = (kind: string) => {
    setBusy(kind);
    api<BusinessView>(`/account/settings/branding/${kind}`, 'DELETE')
      .then(setView)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(null));
  };

  return (
    <div class="split">
      <div class="stack">
        <SectionCard
          name="branding" view={view} onSaved={setView} title="Logo and colours"
          intro="How your emails, invoices and pages look."
          before={() => (
            <div class="brand-files">
              {BRAND_FILES.map(([kind, label, hint]) => {
                const address = text(section.value[kind]);
                return (
                  <div class="brand-file" key={kind}>
                    <div class={`brand-file__img${kind === 'logo_dark' ? ' brand-file__img--dark' : ''}`}>
                      {address ? <img src={address} alt={`Your ${label.toLowerCase()}`} /> : <span class="muted">None yet</span>}
                    </div>
                    <div>
                      <strong>{label}</strong>
                      <small class="muted">{hint}</small>
                      <div class="row-actions row-actions--left">
                        <label class="btn btn--plain">
                          {busy === kind ? 'Working…' : address ? 'Replace' : 'Upload'}
                          <input type="file" class="sr-only" accept="image/png,image/jpeg,image/webp,image/svg+xml"
                                 onChange={(e) => upload(kind, e.currentTarget.files?.[0])} />
                        </label>
                        {address && <Button variant="link" onClick={() => remove(kind)}>Remove</Button>}
                      </div>
                    </div>
                  </div>
                );
              })}
              {error && <Notice tone="error">{error}</Notice>}
            </div>
          )}
          fields={[
            { path: 'accent', label: 'Accent colour', kind: 'colour', hint: 'Buttons and headings in your emails and pages.' },
            { path: 'email_footer', label: 'Email footer', kind: 'textarea', wide: true, hint: 'Shown at the bottom of every email, under your address.' },
          ]}
        />
      </div>
      <Previews view={view} />
    </div>
  );
}

function Previews({ view }: { view: BusinessView }) {
  const p = view.sections.profile!.value;
  const b = view.sections.branding!.value;
  const t = view.sections.tax!.value;
  const r = view.sections.regional!.value;
  const name = text(p.trading_name) || text(p.business_name) || 'Your business';
  const accent = text(b.accent) || '#2f7a68';
  const money = (n: number) => {
    try {
      return new Intl.NumberFormat(undefined, { style: 'currency', currency: text(r.currency) || 'AUD' }).format(n);
    } catch {
      return n.toFixed(2);
    }
  };
  const rate = Number(t.default_rate ?? 0) || 0;
  const address = p.address as Value | undefined;
  const lines = address ? [text(address.line1), [text(address.city), text(address.region), text(address.postcode)].filter(Boolean).join(' ')].filter(Boolean) : [];
  return (
    <aside class="stack previews" aria-label="Previews">
      <div class="preview">
        <p class="preview__label">Sample invoice</p>
        <div class="preview__paper">
          <div class="preview__top">
            {b.logo_light ? <img src={text(b.logo_light)} alt="" class="preview__logo" /> : <strong>{name}</strong>}
            <span style={{ color: accent }} class="preview__title">Invoice</span>
          </div>
          <p class="small">{text(p.business_name) || name}<br />{lines.map((l) => <>{l}<br /></>)}
            {t.registration_number ? <>{text(t.registration_label) || 'Number'} {text(t.registration_number)}</> : null}</p>
          <table class="preview__table">
            <tbody>
              <tr><td>Two large sourdough loaves</td><td>{money(24)}</td></tr>
              {t.registered && rate > 0 && <tr><td>{text(t.tax_name) || 'Tax'} {rate}%</td><td>{money((24 * rate) / 100)}</td></tr>}
              <tr class="preview__total"><td>Total</td><td style={{ color: accent }}>{money(t.registered ? 24 * (1 + rate / 100) : 24)}</td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <div class="preview">
        <p class="preview__label">Sample email</p>
        <div class="preview__paper">
          {b.logo_light ? <img src={text(b.logo_light)} alt="" class="preview__logo" /> : <strong>{name}</strong>}
          <p>Hi Sam,</p>
          <p>Thanks for your order. Your invoice is attached.</p>
          <span class="preview__button" style={{ background: accent }}>View invoice</span>
          <p class="small muted preview__footer">{text(b.email_footer) || name}{lines.length ? ` · ${lines.join(', ')}` : ''}</p>
        </div>
      </div>
    </aside>
  );
}

// ---------------------------------------------------------------------------
// Who can change what (owner only)

function AdminAreas({ view, setView }: { view: BusinessView; setView: (v: BusinessView) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toggle = (section: string, allowed: boolean) => {
    setBusy(true);
    api<BusinessView>('/account/settings-admins', 'PUT', { [section]: allowed })
      .then(setView)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };
  return (
    <Card title="What admins can change">
      <p class="muted">You can always change everything. Tick what admins may change too.</p>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="form-grid">
        {Object.entries(view.admin_areas).map(([section, allowed]) => (
          <Checkbox key={section} label={view.sections[section]!.label} checked={allowed} disabled={busy}
                    onChecked={(v) => toggle(section, v)} />
        ))}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Sending email

interface MailEntry {
  id: string; app: string | null; to: string; subject: string; status: 'waiting' | 'sent' | 'failed';
  via: string; attempts: number; error: string; created_at: string; sent_at: string | null;
}

const VIA: Record<string, string> = {
  notifications: 'Campaign', account: 'Your sending', server: "The server's mail", '': '',
};

export function Sending() {
  const [loaded] = useLoad(loadBusiness);
  const [view, setView] = useState<BusinessView | null>(null);
  useEffect(() => {
    if (loaded.state === 'ready') setView(loaded.data);
  }, [loaded]);
  return (
    <>
      <PageHeader title="Business" intro="How email from your apps reaches people: invoices, booking reminders, form replies." />
      <BusinessTabs view={view} here="/business/sending" />
      <Loading result={loaded}>{() => view && <SendingBody view={view} setView={setView} />}</Loading>
    </>
  );
}

function SendingBody({ view, setView }: { view: BusinessView; setView: (v: BusinessView) => void }) {
  const section = view.sections.sending!;
  const method = text(section.value.method);
  const smtpSet = Boolean((section.value.smtp as Value | undefined)?.password_set);
  const keySet = Boolean((section.value.provider as Value | undefined)?.api_key_set);
  const methods: Array<[string, string]> = [['', 'Choose…'], ['smtp', 'Your mail server (SMTP)']];
  if (view.relay_available) methods.push(['relay', 'The Studio Apps relay']);
  methods.push(['provider', 'An email provider']);

  return (
    <div class="stack">
      {!view.sending_ready && (
        <Notice tone="info">
          Until this is set up, your apps' email goes out through the server's mail with your business's email for replies.
        </Notice>
      )}
      <SectionCard
        name="sending" view={view} onSaved={setView} title="Sending email"
        intro="Your apps send through this. The password is kept here and never shown again."
        fields={[
          { path: 'method', label: 'Send with', kind: 'select', options: methods, wide: true },
          { path: 'from_name', label: 'From name', placeholder: 'Acme Bakery' },
          { path: 'from_email', label: 'From email', kind: 'email', placeholder: 'hello@yourbusiness.com' },
          { path: 'reply_to', label: 'Replies go to', kind: 'email', hint: 'Leave blank to use the From email.' },
          ...(method === 'smtp'
            ? ([
                { path: 'smtp.host', label: 'Mail server', placeholder: 'smtp.yourprovider.com' },
                { path: 'smtp.port', label: 'Port', kind: 'number' },
                { path: 'smtp.security', label: 'Security', kind: 'select', options: [['starttls', 'STARTTLS (usually 587)'], ['tls', 'TLS (usually 465)'], ['none', 'None']] },
                { path: 'smtp.username', label: 'Username' },
                { path: 'smtp.password', label: 'Password', kind: 'password', hint: smtpSet ? 'Saved. Leave blank to keep it.' : undefined },
              ] as FieldSpec[])
            : []),
          ...(method === 'relay'
            ? ([
                { path: 'relay_username', label: 'Relay username' },
                { path: 'relay_password', label: 'Relay password', kind: 'password', hint: 'From your Studio Apps account.' },
              ] as FieldSpec[])
            : []),
          ...(method === 'provider'
            ? ([
                { path: 'provider.name', label: 'Provider', kind: 'select', options: [['', 'Choose…'], ['postmark', 'Postmark'], ['mailgun', 'Mailgun'], ['smtp2go', 'SMTP2GO'], ['authsmtp', 'AuthSMTP'], ['ses', 'Amazon SES']],
                  hint: 'StudioHub sends through Postmark directly. For the others, choose Your mail server and use their SMTP details; Campaign uses the key for bulk sending.' },
                { path: 'provider.api_key', label: 'API key', kind: 'password', hint: keySet ? 'Saved. Leave blank to keep it.' : undefined },
                { path: 'provider.domain', label: 'Sending domain' },
              ] as FieldSpec[])
            : []),
        ]}
      />
      {section.can_edit && <TestSend ready={view.sending_ready} />}
      {view.apps_sending.length > 0 && <AppsSending view={view} setView={setView} canEdit={section.can_edit} />}
      <MailLog />
    </div>
  );
}

function TestSend({ ready }: { ready: boolean }) {
  const { session } = useSession();
  const [to, setTo] = useState(session.user.email);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);
  const send = () => {
    setBusy(true);
    setResult(null);
    api<{ sent: boolean; to?: string; error?: string }>('/account/sending/test', 'POST', { to })
      .then((r) => setResult(r.sent ? { tone: 'success', text: `Sent to ${r.to}. Check it arrived.` } : { tone: 'error', text: `It didn't send: ${r.error}` }))
      .catch((e: unknown) => setResult({ tone: 'error', text: describe(e) }))
      .finally(() => setBusy(false));
  };
  return (
    <Card title="Send a test">
      <div class="form-grid">
        <Field label="Send it to" type="email" value={to} onValue={setTo} />
      </div>
      <div class="row-actions row-actions--left">
        <Button busy={busy} disabled={!ready} title={ready ? undefined : 'Save how email is sent first'} onClick={send}>Send a test</Button>
      </div>
      {result && <Notice tone={result.tone}>{result.text}</Notice>}
    </Card>
  );
}

function AppsSending({ view, setView, canEdit }: { view: BusinessView; setView: (v: BusinessView) => void; canEdit: boolean }) {
  const [error, setError] = useState<string | null>(null);
  const change = (slug: string, throughHub: boolean) =>
    api<BusinessView>(`/account/sending/apps/${slug}`, 'PUT', { through_hub: throughHub })
      .then(setView)
      .catch((e: unknown) => setError(describe(e)));
  return (
    <Card title="Each app">
      <p class="muted">Apps send through the setup above. Untick one to have it use its own sending settings instead.</p>
      {error && <Notice tone="error">{error}</Notice>}
      {view.apps_sending.map((a) => (
        <Checkbox key={a.slug} label={`${a.name} sends through StudioHub`} checked={a.through_hub} disabled={!canEdit}
                  onChecked={(v) => void change(a.slug, v)} />
      ))}
    </Card>
  );
}

function MailLog() {
  const [only, setOnly] = useState('');
  const [log, reload] = useLoad(() => api<{ data: MailEntry[] }>(`/account/sending/log${only ? `?status=${only}` : ''}`), [only]);
  const retry = (id: string) => void api(`/account/sending/log/${id}/retry`, 'POST').then(reload);
  const clear = () => void api('/account/sending/log/dismiss', 'POST').then(reload);
  return (
    <Card title="Sent email">
      <div class="row-actions row-actions--left">
        <Select label="Show" value={only} onValue={setOnly} options={[['', 'Everything'], ['failed', "Didn't send"], ['waiting', 'Waiting to send'], ['sent', 'Sent']]} />
        {only === 'failed' && <Button variant="link" onClick={clear}>Clear from Needs attention</Button>}
      </div>
      <Loading result={log}>
        {() =>
          log.state === 'ready' && log.data.data.length === 0 ? (
            <EmptyState title="Nothing yet">Email your apps send shows here, with what happened to each.</EmptyState>
          ) : (
            log.state === 'ready' && (
              <table class="table">
                <thead><tr><th>When</th><th>App</th><th>To</th><th>Subject</th><th>What happened</th><th /></tr></thead>
                <tbody>
                  {log.data.data.map((m) => (
                    <tr key={m.id}>
                      <td>{formatDate(m.created_at)}</td>
                      <td>{m.app ?? 'StudioHub'}</td>
                      <td>{m.to}</td>
                      <td>{m.subject}</td>
                      <td>
                        {m.status === 'sent' && <Badge tone="success">Sent{VIA[m.via] ? ` · ${VIA[m.via]}` : ''}</Badge>}
                        {m.status === 'waiting' && <Badge tone="warning">Trying again soon</Badge>}
                        {m.status === 'failed' && <Badge tone="danger">Didn't send</Badge>}
                        {m.error && <small class="muted block">{m.error}</small>}
                      </td>
                      <td>{m.status === 'failed' && <Button variant="link" onClick={() => retry(m.id)}>Send again</Button>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )
          )
        }
      </Loading>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Role names

export function RoleNames() {
  const [loaded] = useLoad(loadBusiness);
  const [view, setView] = useState<BusinessView | null>(null);
  const [names, setNames] = useState<Record<string, Record<string, string>>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (loaded.state !== 'ready') return;
    setView(loaded.data);
    setNames(((loaded.data.sections.roles!.value.names as Record<string, Record<string, string>>) ?? {}));
  }, [loaded]);

  const save = () => {
    setBusy(true);
    setError(null);
    setSaved(false);
    const cleaned: Record<string, Record<string, string>> = {};
    for (const [app, roles] of Object.entries(names))
      for (const [role, name] of Object.entries(roles)) if (name.trim()) (cleaned[app] ??= {})[role] = name.trim();
    api<BusinessView>('/account/settings/roles', 'PUT', { names: cleaned })
      .then((next) => {
        setView(next);
        setNames((next.sections.roles!.value.names as Record<string, Record<string, string>>) ?? {});
        setSaved(true);
      })
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };

  return (
    <>
      <PageHeader title="Business" intro="Call each role what your business calls it. What people can do doesn't change, only the name they see." />
      <BusinessTabs view={view} here="/business/roles" />
      <Loading result={loaded}>
        {() =>
          view && (
            <div class="stack">
              <LockedField lock={view.sections.roles!.can_edit ? null : 'owner'}>
                {view.role_apps.map((app) => (
                  <Card key={app.slug} title={app.name}>
                    <div class="form-grid">
                      {app.roles.map((role) =>
                        role.id === 'owner' ? (
                          <Field key={role.id} label="Owner" value="Owner" onValue={() => undefined} disabled hint="Owner keeps its name everywhere." />
                        ) : (
                          <div key={role.id}>
                            <Field
                              label={`${role.name} (${role.id})`} value={names[app.slug]?.[role.id] ?? ''} placeholder={role.name}
                              onValue={(v) => setNames({ ...names, [app.slug]: { ...(names[app.slug] ?? {}), [role.id]: v } })}
                            />
                            {names[app.slug]?.[role.id] && (
                              <Button variant="link" onClick={() => setNames({ ...names, [app.slug]: { ...(names[app.slug] ?? {}), [role.id]: '' } })}>
                                Reset to default
                              </Button>
                            )}
                          </div>
                        ),
                      )}
                    </div>
                  </Card>
                ))}
              </LockedField>
              {error && <Notice tone="error">{error}</Notice>}
              {view.sections.roles!.can_edit && (
                <div class="row-actions row-actions--left">
                  <Button variant="primary" busy={busy} onClick={save}>Save role names</Button>
                  {saved && <span class="muted" role="status">Saved. Your apps show the new names within seconds.</span>}
                </div>
              )}
            </div>
          )
        }
      </Loading>
    </>
  );
}

// ---------------------------------------------------------------------------
// Joining: details the apps already had (design §5.4)

interface Offer {
  id: string;
  app: { slug: string; name: string };
  received_at: string;
  sections: Array<{ section: string; label: string; hub_empty: boolean; fields: Array<{ path: string; app: unknown; hub: unknown }> }>;
}

const LABELS: Record<string, string> = {
  business_name: 'Business name', trading_name: 'Trading name', email: 'Email', phone: 'Phone', website: 'Website',
  'address.line1': 'Street address', 'address.line2': 'Address line 2', 'address.city': 'Town or city',
  'address.region': 'State or region', 'address.postcode': 'Postcode', 'address.country': 'Country',
  logo_light: 'Logo', logo_dark: 'Logo for dark backgrounds', icon: 'Icon', accent: 'Accent colour', email_footer: 'Email footer',
  country: 'Country', time_zone: 'Time zone', currency: 'Currency', date_format: 'Dates', week_starts: 'Weeks start on',
  financial_year_start: 'Financial year starts', tax_name: 'Tax name', registration_label: 'Number called',
  registration_number: 'Number', registered: 'Registered for tax', default_rate: 'Usual rate', method: 'Send with',
  from_name: 'From name', from_email: 'From email', reply_to: 'Replies go to', 'smtp.host': 'Mail server', 'smtp.port': 'Port',
  'smtp.security': 'Security', 'smtp.username': 'Username', 'smtp.password': 'Password', names: 'Role names',
  address: 'Website address', origins: 'Other addresses',
};

const shown = (v: unknown) => (v === null || v === undefined || v === '' ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v));

export function Joining() {
  const [loaded, reload] = useLoad(() => api<{ data: Offer[] }>('/account/settings/offers'));
  const [view] = useLoad(loadBusiness);
  return (
    <>
      <PageHeader title="Business" intro="Some apps already had your details. Choose, field by field, which to use for every app. Nothing changes until you press Use these." />
      <BusinessTabs view={view.state === 'ready' ? view.data : null} here="/business/joining" />
      <Loading result={loaded}>
        {() =>
          loaded.state === 'ready' && loaded.data.data.length === 0 ? (
            <EmptyState title="Nothing to choose" action={<Link href="/business" class="btn btn--primary">Back to Business</Link>}>
              Your apps' details all match what's here.
            </EmptyState>
          ) : (
            loaded.state === 'ready' && <div class="stack">{loaded.data.data.map((o) => <OfferCard key={o.id} offer={o} onDone={reload} />)}</div>
          )
        }
      </Loading>
    </>
  );
}

function OfferCard({ offer, onDone }: { offer: Offer; onDone: () => void }) {
  const initial: Record<string, boolean> = {};
  for (const s of offer.sections) for (const f of s.fields) initial[`${s.section}.${f.path}`] = s.hub_empty;
  const [use, setUse] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const apply = () => {
    setBusy(true);
    api(`/account/settings/offers/${offer.id}`, 'POST', { use: Object.keys(use).filter((k) => use[k]) })
      .then(onDone)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };
  const keep = () => void api(`/account/settings/offers/${offer.id}`, 'DELETE').then(onDone);
  return (
    <Card title={`From ${offer.app.name}`}>
      <p class="muted">{offer.app.name} had these when it joined on {formatDate(offer.received_at)}.</p>
      {offer.sections.map((s) => (
        <fieldset key={s.section} class="offer">
          <legend>{s.label}{s.hub_empty && <Badge tone="accent">Empty here</Badge>}</legend>
          <table class="table">
            <thead><tr><th>Detail</th><th>In StudioHub</th><th>In {offer.app.name}</th></tr></thead>
            <tbody>
              {s.fields.map((f) => {
                const key = `${s.section}.${f.path}`;
                return (
                  <tr key={key}>
                    <th scope="row">{LABELS[f.path] ?? f.path}</th>
                    <td>
                      <label class="check"><input type="radio" name={key} checked={!use[key]} onChange={() => setUse({ ...use, [key]: false })} /> <span>{shown(f.hub)}</span></label>
                    </td>
                    <td>
                      <label class="check"><input type="radio" name={key} checked={Boolean(use[key])} onChange={() => setUse({ ...use, [key]: true })} /> <span>{shown(f.app)}</span></label>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </fieldset>
      ))}
      {error && <Notice tone="error">{error}</Notice>}
      <div class="row-actions row-actions--left">
        <Button variant="primary" busy={busy} onClick={apply}>Use these for every app</Button>
        <Button variant="link" onClick={keep}>Keep what's in StudioHub</Button>
      </div>
    </Card>
  );
}
