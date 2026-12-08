/**
 * How to do what each screen is for: up to three short steps, and a thing or two that's good to
 * know. Shown in the right panel. Plain words, and the exact words on the buttons.
 */

interface HowTo { steps?: string[]; good?: string[] }

/** Most specific first: the first that matches is used. */
const HOW_TO: Array<[screen: RegExp, help: HowTo]> = [
  [/^\/$/, {
    steps: ['Click an app to open it.', 'Look on the left for anything that needs you.', 'Press Choose figures to change what an app shows.'],
    good: ['One password opens all your apps.', 'Press × to put something aside until tomorrow.'],
  }],
  [/^\/people\/new/, {
    steps: ['Put in their name and email.', 'Tick the apps they will use.', 'Send it. They get an email to choose a password.'],
    good: ['Admins can manage people and apps. Users just use the apps you give them.'],
  }],
  [/^\/people\/roles/, {
    steps: ['Type the word you use, like Staff.', 'Press Save.'],
    good: ['Only the name changes. What each role can do stays the same.'],
  }],
  [/^\/people\/admins/, {
    steps: ['Tick what admins may change.', 'Press Save.'],
    good: ['You can always change everything.'],
  }],
  [/^\/people\/.+/, {
    steps: ['Choose the apps they can open.', 'Choose their role in each one.'],
    good: ['Suspending stops them signing in but keeps everything.', 'Removing deletes them from every app.'],
  }],
  [/^\/people/, {
    steps: ['Press Add someone.', 'Put in their name and email, and tick their apps.', 'They get an email to choose a password.'],
    good: ['Click someone to change their apps.'],
  }],
  [/^\/apps\/add/, {
    steps: ['Press Check for new apps and versions.', 'Press Install to add an app, or Update for a newer version.', 'Wait a minute or two.'],
    good: ['Your data stays as it is when an app updates.'],
  }],
  [/^\/apps\/changes/, {
    good: ['What has been installed and updated, newest first.'],
  }],
  [/^\/apps/, {
    steps: ['Choose Add or update.', 'Press Check for new apps and versions.', 'Press Install or Update.'],
  }],
  [/^\/automations\/.+/, {
    steps: ['Choose what starts it, like a form being answered.', 'Add a step for each thing that should happen.', 'Press Test with a sample, then save.'],
    good: ['A test sends nothing and changes nothing.', 'It can only do what you are allowed to do.'],
  }],
  [/^\/automations/, {
    steps: ['Press New automation.', 'Choose what starts it.', 'Choose what happens next.'],
    good: ['For example: when someone fills in a form, add them to your newsletter.', 'Bringing in lots of data? Press Pause them all first.'],
  }],
  [/^\/business\/joining/, {
    steps: ['Look at what each app already had.', 'Pick the one that is right.'],
    good: ['It is then used in every app.'],
  }],
  [/^\/business\/country/, {
    steps: ['Choose your country.', 'Press Fill in the usual.', 'Check it, then press Save.'],
  }],
  [/^\/business\/logo/, {
    steps: ['Add your logo.', 'Choose your colour.'],
    good: ['Your apps use them on emails and invoices.'],
  }],
  [/^\/business/, {
    steps: ['Put in your business name and address.', 'Press Save.', 'Do the same on the other tabs.'],
    good: ['You type it once here, and every app uses it.'],
  }],
  [/^\/settings\/email/, {
    steps: ['Get the SMTP details from your email provider.', 'Copy them in here.', 'Press Send a test and save.'],
    good: ['This is the only place to set up email. All your apps use it.', 'If the test fails, nothing changes.'],
  }],
  [/^\/settings\/bulk/, {
    steps: ['Put in the address your newsletters come from.', 'If your email provider gave you a bulk server, choose it.', 'Press Send a test and save.'],
    good: ['Only for Campaign. Most people can leave this alone.'],
  }],
  [/^\/settings\/sent/, {
    steps: ['Find the email.', 'If it did not go, press Send again.'],
  }],
  [/^\/settings\/backups/, {
    steps: ['Press Back up now before any big change.', 'To go back to an earlier day, choose it and restore.'],
    good: ['Everything is backed up for you on the days you choose.', 'Restoring puts all your apps back as they were that day.'],
  }],
  [/^\/settings\/backup-settings/, {
    steps: ['Choose how often to back up.', 'Choose how many to keep.', 'Press Save.'],
    good: ['Once a day suits most people.'],
  }],
  [/^\/settings\/offsite/, {
    steps: ['Choose where to keep the copies.', 'Put in the details they gave you.', 'Press Test and save.'],
    good: ['If this server is ever lost, your data is not.'],
  }],
  [/^\/settings\/updates/, {
    steps: ['Choose which apps update themselves.', 'Choose a quiet time of day.', 'Press Save.'],
    good: ['If a new version does not work, the old one stays.'],
  }],
  [/^\/settings\/domain/, {
    steps: ['Type the new address.', 'Add the record it shows you where you bought the name.', 'Check it, then move.'],
    good: ['The old address still works for 30 days.', 'Ask whoever looks after your website if you are stuck.'],
  }],
  [/^\/settings\/history/, {
    steps: ['Choose who or what to look for.', 'Read down the list.'],
    good: ['Every change made here is kept for a year.'],
  }],
  [/^\/settings\/account/, {
    good: ['Let support in to help you, or close this account.'],
  }],
  [/^\/settings/, {
    steps: ['Choose a tab.', 'Change what you need.', 'Press Save.'],
  }],
  [/^\/me\/appearance/, {
    steps: ['Pick a colour you like.', 'Choose light or dark.'],
    good: ['It saves as you go, and only changes your screens.'],
  }],
  [/^\/me\/devices/, {
    steps: ['Look for one you do not know.', 'Sign it out, then change your password.'],
  }],
  [/^\/me\/password/, {
    steps: ['Type your password.', 'Type a new one.', 'Press Save.'],
  }],
  [/^\/me/, {
    steps: ['Check your name and email.', 'Press Save.'],
  }],
];

export function howTo(path: string): HowTo | undefined {
  return HOW_TO.find(([screen]) => screen.test(path))?.[1];
}

/** The numbered steps for this screen, then anything good to know. */
export function HowToPanel({ path }: { path: string }) {
  const help = howTo(path);
  if (!help) return null;
  return (
    <div class="howto">
      {help.steps && <ol class="howto__steps">{help.steps.map((s) => <li key={s}>{s}</li>)}</ol>}
      {help.good && help.steps && <h3>Good to know</h3>}
      {help.good && <ul class="howto__good">{help.good.map((g) => <li key={g}>{g}</li>)}</ul>}
    </div>
  );
}
