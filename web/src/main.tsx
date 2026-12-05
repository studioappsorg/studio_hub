import { configureUi, startTheme } from '@studioapps/ui';
import { render } from 'preact';
import { App } from './app';
import { navigate } from './router';

// The hub lives at the address's root; its remembered choices are its own (apps have theirs).
configureUi({ navigate: (href) => navigate(href), prefsPrefix: 'hub_pref_', basePath: '' });
startTheme();
render(<App />, document.getElementById('app')!);
