/** The bar above every app and the hub's own screens (/_hub/bar.js), and the box it opens. */

interface Bar {
  show: () => void;
  hide: () => void;
  close: () => void;
  ready: () => void;
}

declare global {
  interface Window {
    StudioHubBar?: Bar;
  }
}

export const bar = (): Bar | undefined => window.StudioHubBar;

/** Inside the bar's box: only Your account or Appearance, without the hub around it. */
export const BOXED = window.parent !== window;

/** The bar that opened this box. */
export const opener = (): Bar | undefined => (BOXED ? window.parent.StudioHubBar : undefined);
