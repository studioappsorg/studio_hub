/**
 * Automations in plain words and pictures (design §6): each one drawn as its apps' icons joined
 * by arrows, with a sentence beside it. Shared by the list and the editor.
 */

import { Fragment } from 'preact';
import { AppIcon } from './icons';
import type { AutomationCatalog, AutomationDraft, CatalogApp, Condition, ConditionOp } from './api';

export const HUB = 'hub';

export const OP_WORDS: Record<ConditionOp, string> = {
  equals: 'is',
  not_equals: "isn't",
  contains: 'contains',
  not_contains: "doesn't contain",
  is_empty: 'is empty',
  is_not_empty: "isn't empty",
  greater_than: 'is more than',
  less_than: 'is less than',
};

export const NO_VALUE: ConditionOp[] = ['is_empty', 'is_not_empty'];

export function appOf(catalog: AutomationCatalog | null, slug: string): CatalogApp | undefined {
  return catalog?.apps.find((a) => a.slug === slug);
}

function appName(catalog: AutomationCatalog | null, slug: string): string {
  return appOf(catalog, slug)?.name ?? slug;
}

/** "response.received" → "a response is received". */
export function eventWords(type: string): string {
  const dot = type.indexOf('.');
  if (dot < 0) return type.replace(/[_-]/g, ' ');
  const noun = type.slice(0, dot).replace(/[_-]/g, ' ');
  const verb = type.slice(dot + 1).replace(/[._-]/g, ' ');
  return `${/^[aeiou]/i.test(noun) ? 'an' : 'a'} ${noun} is ${verb}`;
}

/** "response.received" → "Response received", for menus. */
export function eventLabel(type: string): string {
  const words = type.replace(/[._-]/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "event.customer.email" → "customer email". */
export function fieldWords(field: string): string {
  return field.replace(/^\{\{\s*|\s*\}\}$/g, '').replace(/^event\./, '').replace(/[._]/g, ' ');
}

export function valueWords(value: unknown): string {
  if (value === true || (typeof value === 'string' && ['true', 'yes'].includes(value.trim().toLowerCase()))) return 'yes';
  if (value === false || (typeof value === 'string' && ['false', 'no'].includes(value.trim().toLowerCase()))) return 'no';
  if (typeof value === 'number') return String(value);
  return `“${String(value ?? '')}”`;
}

export function conditionWords(c: Condition): string {
  const base = `${fieldWords(c.field)} ${OP_WORDS[c.op] ?? c.op}`;
  return NO_VALUE.includes(c.op) ? base : `${base} ${valueWords(c.value)}`;
}

function lowerFirst(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

export function stepWords(catalog: AutomationCatalog | null, step: AutomationDraft['steps'][number]): string {
  if (step.app === HUB && step.action === 'wait') {
    const amount = Number(step.input.amount);
    const unit = String(step.input.unit ?? 'days');
    if (Number.isFinite(amount) && amount > 0) return `wait ${amount} ${amount === 1 ? unit.replace(/s$/, '') : unit}`;
    return 'wait';
  }
  const action = appOf(catalog, step.app)?.actions.find((a) => a.id === step.action);
  const name = action ? lowerFirst(action.name) : step.action;
  return step.app === HUB ? name : `${name} in ${appName(catalog, step.app)}`;
}

/** "When a response is received in Forms, if consent is yes: add to a list in Campaign." */
export function sentence(catalog: AutomationCatalog | null, a: AutomationDraft): string {
  if (!a.trigger.app || !a.trigger.event) return 'Choose what starts it.';
  const when = `When ${eventWords(a.trigger.event)} in ${appName(catalog, a.trigger.app)}`;
  const conditions = a.trigger.conditions.filter((c) => c.field);
  const only = conditions.length ? `, if ${conditions.map(conditionWords).join(' and ')}` : '';
  const steps = a.steps.filter((s) => s.app && s.action).map((s) => stepWords(catalog, s));
  return `${when}${only}: ${steps.length ? steps.join(', then ') : 'nothing yet'}.`;
}

/** The trigger's app, then each step's, joined by arrows. Pointing at one says what happens there. */
export function Flow({ catalog, automation }: { catalog: AutomationCatalog | null; automation: AutomationDraft }) {
  const { app, event } = automation.trigger;
  const marks: Array<[slug: string, tip: string]> = [];
  if (app) marks.push([app, `${appName(catalog, app)}: ${event ? `when ${eventWords(event)}` : 'starts it'}`]);
  for (const step of automation.steps) {
    if (!step.app) continue;
    const wait = step.app === HUB && step.action === 'wait';
    const what = stepWords(catalog, step).replace(` in ${appName(catalog, step.app)}`, '');
    marks.push([wait ? 'wait' : step.app, `${step.app === HUB ? 'StudioHub' : appName(catalog, step.app)}: ${what}`]);
  }
  return (
    <span class="flow">
      {marks.map(([slug, tip], i) => (
        <Fragment key={i}>
          {i > 0 && <span class="flow__arrow" aria-hidden="true">→</span>}
          <span class="has-tip" tabIndex={0} role="img" aria-label={tip} data-tip={tip}>
            <AppIcon slug={slug} name={appName(catalog, slug)} icon={appOf(catalog, slug)?.icon} />
          </span>
        </Fragment>
      ))}
    </span>
  );
}

export const RUN_WORDS: Record<string, string> = {
  queued: 'waiting its turn',
  running: 'running',
  done: 'worked',
  failed: 'failed',
  stopped: 'stopped',
};
