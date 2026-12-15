import { canvasContext } from './core.js';
// Content scripts never receive credentials or a general-purpose fetch proxy.
const ready = Promise.all([
  chrome.storage.session.setAccessLevel({ accessLevel: 'TRUSTED_CONTEXTS' }),
  chrome.storage.local.setAccessLevel({ accessLevel: 'TRUSTED_CONTEXTS' })
]);
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || message?.type !== 'ACA_CONTEXT') return false;
  // Only the packaged extension UI may ask. No externally_connectable entry exists.
  const path = (() => { try { return new URL(sender.url).pathname; } catch { return ''; } })();
  if (path !== '/panel.html' || !sender.url?.startsWith('chrome-extension://')) return false;
  (async () => {
    await ready;
    const tab = sender.tab?.id != null
      ? await chrome.tabs.get(sender.tab.id)
      : (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
    respond({ context: canvasContext(tab?.url), tabId: tab?.id });
  })().catch(() => respond({ context: null }));
  return true;
});
