/**
 * Help for each screen, shown in the right panel (design §3.2). Plain words: what the screen is
 * for, and the one or two things people usually come to do there.
 */

import type { ComponentChildren } from 'preact';
import { match } from './router';

interface Help {
  title: string;
  body: ComponentChildren;
}

const HELP: Array<[pattern: string, help: Help]> = [
  ['/', {
    title: 'Home',
    body: (
      <>
        <p>Each tile opens one of your apps, with a figure or two from it. You stay signed in to all of them with this one password.</p>
        <p>Choose figures to pick which ones a tile shows. You only see figures your role in that app allows.</p>
        <p>Anything that needs you, from StudioHub or your apps, shows on the left. Put an item aside with × and it's back tomorrow, or sooner if there are more of it.</p>
        <p>Recent activity is what's happened in your apps lately.</p>
      </>
    ),
  }],
  ['/people', {
    title: 'People',
    body: (
      <>
        <p>Everyone who can sign in, and the apps each person can open.</p>
        <p>To add someone, press <strong>Add someone</strong>. They get an email with a link to choose a password.</p>
        <p>Open a person to choose their apps, or to suspend or remove them.</p>
      </>
    ),
  }],
  ['/people/new', {
    title: 'Adding someone',
    body: (
      <>
        <p>Enter their name and email, and choose the apps they'll use. You can change this later.</p>
        <p><strong>Admins</strong> can manage people and apps. <strong>Users</strong> just use the apps they're given.</p>
      </>
    ),
  }],
  ['/automations', {
    title: 'Automations',
    body: (
      <>
        <p>An automation waits for something to happen in one app, like a form being answered, then does things in your other apps, one step after another.</p>
        <p>Each row shows the apps it joins and what it does, in a sentence. Open one to change it.</p>
        <p><strong>Pause them all</strong> while you import a lot of data, so nothing runs for every row. Runs already going wait and carry on when you switch them back on.</p>
      </>
    ),
  }],
  ['/automations/new', {
    title: 'Making an automation',
    body: (
      <>
        <p>Choose the event that starts it, and add conditions if it should only run some of the time.</p>
        <p>Then add steps. Each one is something an app can do. Fill in its boxes with fixed words, or use <strong>Insert a value</strong> to take them from the event or an earlier step.</p>
        <p><strong>Test with a sample</strong> shows what it would do with an example of the event. Nothing is sent or changed.</p>
        <p>It runs with your roles in each app, so you can only choose actions your roles allow.</p>
      </>
    ),
  }],
  ['/automations/:id', {
    title: 'An automation',
    body: (
      <>
        <p>Change any step, then save. Saving makes you its author: from then on it runs with your roles in each app.</p>
        <p><strong>Test with a sample</strong> shows what it would do with an example of the event. Nothing is sent or changed.</p>
        <p>Pausing stops new runs. Runs already going wait at their next step until it's switched back on.</p>
      </>
    ),
  }],
  ['/people/:id', {
    title: 'One person',
    body: (
      <>
        <p>On Apps, choose which apps they can open and their role in each. Changes reach the app within seconds.</p>
        <p>Suspending stops them signing in but keeps everything. Removing deletes them from every app.</p>
      </>
    ),
  }],
  ['/apps', {
    title: 'Apps',
    body: (
      <>
        <p>The apps installed here. Add one from the list and it's ready for your team in a minute or two.</p>
        <p>Updates show under <strong>Add or update</strong>. Settings has a tab for updating automatically.</p>
      </>
    ),
  }],
  ['/settings/backups', {
    title: 'Backups',
    body: (
      <>
        <p>StudioHub backs up everything in your apps every day. You can also back up now, before a big change.</p>
        <p>Restoring puts all your apps' data back as it was at that backup.</p>
      </>
    ),
  }],
  ['/settings/updates', {
    title: 'Updates',
    body: (
      <>
        <p>Choose whether StudioHub and each app update themselves or tell you first. You can always update by hand on the Apps screen.</p>
        <p>An update starts the new version beside the old one and switches only once it works. A version that fails isn't tried again by itself.</p>
        <p>The window keeps automatic updates to a quiet time, in your time zone.</p>
      </>
    ),
  }],
  ['/settings/domain', {
    title: 'Domain',
    body: (
      <>
        <p>The address StudioHub and all its apps are at. To move, add the DNS record shown, check it, then move.</p>
        <p>Nothing changes until the new address works securely. The old one sends people on for 30 days, and you can go back in that time.</p>
        <p>Everyone signs in again at the new address. Passkeys need adding again there.</p>
      </>
    ),
  }],
  ['/business', {
    title: 'Business',
    body: (
      <>
        <p>Your business's details, entered once here. Every app that uses them shows them, and they can't be changed in the apps.</p>
        <p>On <strong>Country and money</strong>, choose your country and press <strong>Fill in the usual</strong> to start with the right currency, dates and tax.</p>
      </>
    ),
  }],
  ['/people/roles', {
    title: 'Role names',
    body: (
      <>
        <p>Rename roles to the words your business uses, like Staff instead of User.</p>
        <p>Only the name changes. What each role can do stays the same. Owner always stays Owner.</p>
      </>
    ),
  }],
  ['/business/joining', {
    title: 'Details from your apps',
    body: (
      <>
        <p>These apps already had some of your details when they joined StudioHub.</p>
        <p>For each one, pick the version to keep. It's then used in every app.</p>
      </>
    ),
  }],
  ['/settings/history', {
    title: 'History',
    body: (
      <>
        <p>Every change made here: who made it, when, and from which device.</p>
        <p>Use <strong>Who</strong> and <strong>What</strong> to narrow it down, or download it as a spreadsheet.</p>
        <p>Entries are kept for a year.</p>
      </>
    ),
  }],
  ['/me/appearance', {
    title: 'Appearance',
    body: (
      <>
        <p>How StudioHub and all your apps look, just for you. Nobody else's screens change.</p>
        <p>Pick one accent colour. Buttons, links and highlights are worked out from it, so they stay easy to read in light and dark.</p>
        <p>Changes save as you make them.</p>
      </>
    ),
  }],
  ['/me', {
    title: 'Your account',
    body: (
      <>
        <p>Your name and email, your password, where you're signed in, and how everything looks for you.</p>
      </>
    ),
  }],
  ['/me/devices', {
    title: 'Your devices',
    body: (
      <>
        <p>Everywhere you're signed in. Don't recognise one? Sign it out, then change your password.</p>
      </>
    ),
  }],
  ['/settings/email', {
    title: 'Email',
    body: (
      <>
        <p>One mail server for everything: invites, password resets and all your apps.</p>
        <p>Your email provider gives you these details, often under "SMTP".</p>
        <p><strong>Send a test and save</strong> checks they work first. Nothing changes if the test fails.</p>
      </>
    ),
  }],
  ['/settings/sent', {
    title: 'Sent email',
    body: (
      <>
        <p>Every email your apps sent. One that didn't go can be sent again.</p>
      </>
    ),
  }],
  ['/settings/backup-settings', {
    title: 'Backup schedule',
    body: (
      <>
        <p>How often everything is backed up, and how many backups to keep.</p>
      </>
    ),
  }],
  ['/settings/offsite', {
    title: 'Off-site copy',
    body: (
      <>
        <p>Copies each backup somewhere else, so losing this server doesn't mean losing your data.</p>
      </>
    ),
  }],
  ['/settings/account', {
    title: 'Account',
    body: (
      <>
        <p>Let support in, or close this account.</p>
      </>
    ),
  }],
  ['/people/admins', {
    title: 'What admins can change',
    body: (
      <>
        <p>You can always change everything. Tick what admins may change too.</p>
      </>
    ),
  }],
];

export function helpFor(path: string): Help {
  for (const [pattern, help] of HELP) if (pattern === path) return help;
  for (const [pattern, help] of HELP) if (match(pattern, path)) return help;
  const top = `/${path.split('/')[1]}`;
  for (const [pattern, help] of HELP) if (pattern === top) return help;
  return { title: 'Help', body: <p>Use the toolbar at the top to move between sections.</p> };
}
