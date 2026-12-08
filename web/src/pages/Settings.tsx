/** Settings: email, backups, updates and the rest, a tab each. Admins see what they can use. */

import { useSession } from '../session';
import { Card, PageHeader, SettingsGate } from '../ui';
import { Tabs, type Tab } from '../tabs';
import { usePath } from '../router';
import { BackupList, BackupSchedule, DeleteAccount, OffsiteSettings } from './Backups';
import { HostedEmail, MailLog } from './Business';
import { BulkEmail } from './BulkEmail';
import { DomainSettings } from './Domain';
import { EmailSettings } from './EmailSettings';
import { History } from './History';
import { UpdateSettings } from './Server';
import { SupportAccess } from './Users';

export function Settings() {
  const { session } = useSession();
  const path = usePath();
  const owner = session.user.role === 'owner';
  const hosted = session.mode === 'hosted';
  const all: Array<[show: boolean, ...tab: Tab]> = [
    [owner || hosted, '/settings/email', 'Email', () => (hosted ? <HostedEmail /> : <EmailSettings />)],
    [owner && !hosted, '/settings/bulk', 'Bulk email', () => <BulkEmail />],
    [true, '/settings/sent', 'Sent email', () => <MailLog />],
    [true, '/settings/backups', 'Backups', () => <BackupList />],
    [owner && !hosted, '/settings/backup-settings', 'Backup schedule', () => <BackupSchedule />],
    [owner && !hosted, '/settings/offsite', 'Off-site copy', () => <OffsiteSettings />],
    [owner && !hosted, '/settings/updates', 'Updates', () => <UpdateSettings />],
    [owner && !hosted, '/settings/domain', 'Domain', () => <DomainSettings />],
    [true, '/settings/history', 'History', () => <History />],
    [owner, '/settings/account', 'Account', () => <>{!hosted && <Card title="Support"><SupportAccess always /></Card>}<DeleteAccount /></>],
  ];
  const notTheirs = all.some(([show, href]) => !show && href === path);
  return (
    <>
      <PageHeader title="Settings" />
      <SettingsGate allowed={!notTheirs} owner={session.owner_name}>
        <Tabs label="Settings" tabs={all.filter(([show]) => show).map(([, ...tab]) => tab)} />
      </SettingsGate>
    </>
  );
}
