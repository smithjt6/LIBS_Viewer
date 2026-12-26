import { afterEach, describe, expect, it, vi } from 'vitest';
import { initDesktopSession, isDesktopApp, pickFile, pickFolder, type PyWebViewApi } from './desktop';

function makeMockWindow(api?: PyWebViewApi) {
  const target = new EventTarget();
  const win = {
    pywebview: (api ? { api } : undefined) as { api?: PyWebViewApi } | undefined,
    __LIBS_VIEWER_TOKEN__: undefined as string | undefined,
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    addEventListener: target.addEventListener.bind(target),
    removeEventListener: target.removeEventListener.bind(target),
    dispatchEvent: target.dispatchEvent.bind(target),
  };
  return win;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('desktop bridge (pywebview)', () => {
  it('degrades cleanly when running outside a browser or without pywebview', async () => {
    expect(isDesktopApp()).toBe(false);
    await expect(initDesktopSession()).resolves.toBeUndefined();
    await expect(pickFile()).resolves.toBeNull();
    await expect(pickFolder()).resolves.toBeNull();
  });

  it('fetches the session token immediately when window.pywebview.api is already ready', async () => {
    const api: PyWebViewApi = {
      get_session_token: vi.fn().mockResolvedValue('tok-123'),
      pick_file: vi.fn().mockResolvedValue('C:\\data\\sample.tdms'),
      pick_folder: vi.fn().mockResolvedValue('C:\\data'),
    };
    const win = makeMockWindow(api);
    vi.stubGlobal('window', win);

    expect(isDesktopApp()).toBe(true);
    await initDesktopSession();
    expect(win.__LIBS_VIEWER_TOKEN__).toBe('tok-123');
    expect(api.get_session_token).toHaveBeenCalledTimes(1);

    await expect(pickFile()).resolves.toBe('C:\\data\\sample.tdms');
    await expect(pickFolder()).resolves.toBe('C:\\data');
  });

  it('waits for pywebviewready when window.pywebview exists before .api attaches', async () => {
    const api: PyWebViewApi = {
      get_session_token: vi.fn().mockResolvedValue('tok-late'),
      pick_file: vi.fn().mockResolvedValue(null),
      pick_folder: vi.fn().mockResolvedValue(null),
    };
    const win = makeMockWindow();
    const bridgeHolder: { api?: PyWebViewApi } = {};
    win.pywebview = bridgeHolder;
    vi.stubGlobal('window', win);

    const pending = initDesktopSession();
    bridgeHolder.api = api;
    win.dispatchEvent(new Event('pywebviewready'));
    await pending;

    expect(win.__LIBS_VIEWER_TOKEN__).toBe('tok-late');
    await expect(pickFile()).resolves.toBeNull();
    await expect(pickFolder()).resolves.toBeNull();
  });
});
