(() => {
  if (document.getElementById('acadence-extension-root')) return;
  const host = document.createElement('div');
  host.id = 'acadence-extension-root';
  const root = host.attachShadow({ mode: 'closed' });
  const style = document.createElement('style');
  style.textContent = `:host{all:initial!important;position:fixed!important;right:20px!important;bottom:20px!important;z-index:2147483646!important;display:block!important}
    button{font:600 15px system-ui;cursor:pointer;border:1px solid #7A0019;border-radius:28px;background:#7A0019;color:white;padding:14px 22px;box-shadow:0 3px 18px #0003;float:right}
    button:focus-visible{outline:3px solid #FFCC33;outline-offset:3px}
    iframe{display:block;width:min(430px,calc(100vw - 32px));height:min(720px,calc(100dvh - 105px));border:1px solid #CCCCCC;border-radius:16px;box-shadow:0 12px 60px #0003;background:#e6e6e6;margin-bottom:12px;clear:both}
    iframe[hidden]{display:none}`;
  const button = document.createElement('button');
  button.type = 'button';button.textContent = 'Ask Acadence';
  button.setAttribute('aria-expanded', 'false');
  button.setAttribute('aria-controls', 'acadence-chat');
  let frame;
  const close = () => { if (frame) frame.hidden = true; button.textContent = 'Ask Acadence';button.setAttribute('aria-expanded','false');button.focus(); };
  button.addEventListener('click', () => {
    if (!frame) {
      frame = document.createElement('iframe');frame.id = 'acadence-chat';frame.title = 'Acadence course assistant';
      frame.src = chrome.runtime.getURL('panel.html');
      root.insertBefore(frame, button);
    } else if (!frame.hidden) { close(); return; }
    frame.hidden = false;button.textContent = 'Close Acadence';button.setAttribute('aria-expanded','true');frame.focus();
  });
  window.addEventListener('message', event => {
    // This bridge controls visibility only. No tokens, queries, or API responses cross it.
    if (frame && event.source === frame.contentWindow && event.origin === new URL(frame.src).origin && event.data?.type === 'ACA_CLOSE') close();
  });
  root.append(style, button);document.documentElement.append(host);
})();
