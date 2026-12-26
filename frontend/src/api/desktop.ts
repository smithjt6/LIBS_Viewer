/**
 * Desktop bridge between React and Python (`pywebview`, Chunk 3.4).
 *
 * When running inside the native `libs-viewer app` window, `pywebview` injects
 * `window.pywebview.api` exposing the public methods of Python's `DesktopBridge`:
 *   - `get_session_token()`: returns the random per-launch `X-Session-Token`
 *   - `pick_file()`: opens a native OS file picker for `.tdms` / manifests
 *   - `pick_folder()`: opens a native OS folder picker
 *
 * When running in a normal browser (`npm run dev`), `window.pywebview` is undefined,
 * so every helper degrades cleanly (browser dev mode uses `VITE_SESSION_TOKEN` instead).
 */

export interface PyWebViewApi {
  get_session_token(): Promise<string>;
  pick_file(): Promise<string | null>;
  pick_folder(): Promise<string | null>;
}

declare global {
  interface Window {
    pywebview?: {
      api?: PyWebViewApi;
    };
  }
}

/** True when running inside the native pywebview desktop window. */
export function isDesktopApp(): boolean {
  return typeof window !== 'undefined' && typeof window.pywebview !== 'undefined';
}

/**
 * Wait until `window.pywebview.api` is ready (if inside pywebview), fetch the per-launch
 * session token from Python, and store it on `window.__LIBS_VIEWER_TOKEN__` before React mounts.
 *
 * In plain browser dev mode (`!isDesktopApp()`), resolves immediately so `VITE_SESSION_TOKEN`
 * from `.env.development` is used as before.
 */
export async function initDesktopSession(): Promise<void> {
  if (typeof window === 'undefined') return;

  // If the bridge isn't attached yet, bail immediately in Vite dev mode, or wait briefly
  // for pywebview's 'pywebviewready' event in a production build.
  if (!window.pywebview?.api) {
    if (!isDesktopApp() && import.meta.env.DEV) return;

    await new Promise<void>((resolve) => {
      const onReady = () => {
        window.clearTimeout(timer);
        resolve();
      };
      const timer = window.setTimeout(() => {
        window.removeEventListener('pywebviewready', onReady);
        resolve();
      }, 2000);
      window.addEventListener('pywebviewready', onReady, { once: true });
    });
  }

  if (window.pywebview?.api) {
    window.__LIBS_VIEWER_TOKEN__ = await window.pywebview.api.get_session_token();
  }
}

/**
 * Open a native OS file picker (`.tdms` or manifest) via `pywebview`.
 * Returns `null` if cancelled or not running in the desktop app.
 */
export async function pickFile(): Promise<string | null> {
  if (typeof window === 'undefined' || !window.pywebview?.api) return null;
  return window.pywebview.api.pick_file();
}

/**
 * Open a native OS folder picker via `pywebview`.
 * Returns `null` if cancelled or not running in the desktop app.
 */
export async function pickFolder(): Promise<string | null> {
  if (typeof window === 'undefined' || !window.pywebview?.api) return null;
  return window.pywebview.api.pick_folder();
}
