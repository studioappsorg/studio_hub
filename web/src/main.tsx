import { configureUi, startFit, startTheme } from '@studioapps/ui';
import { render } from 'preact';
import { App } from './app';
import { navigate } from './router';

// The hub lives at the address's root; its remembered choices are its own (apps have theirs).
configureUi({ navigate: (href) => navigate(href), prefsPrefix: 'hub_pref_', basePath: '' });
startTheme();
// Scaled to the window, like AstrologyStudio's Fit to screen (Text size is in Appearance).
startFit();
render(<App />, document.getElementById('app')!);
