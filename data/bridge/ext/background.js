// Epic Bridge background script: relays commands between the native host and the WebExtension APIs.
// Commands arrive on the native port as {id, cmd, ...}; replies are {id, result} or {id, error}.

const HOST = 'epic_bridge';
let port = null;

function connect() {
  try {
    port = browser.runtime.connectNative(HOST);
  } catch (e) {
    port = null;
    setTimeout(connect, 2000);
    return;
  }
  port.onMessage.addListener(onCommand);
  port.onDisconnect.addListener(() => {
    port = null;
    setTimeout(connect, 2000);
  });
}

async function activeTabId() {
  const [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  if (!tab) throw new Error('no active tab');
  return tab.id;
}

// Eval is blocked in content sandboxes, but allowed in this event page by the manifest
// CSP. Code is turned into a function here and handed to scripting.executeScript, which
// compiles it in the tab's isolated world (default) or the page's main world.
function toFunction(code, withArgs) {
  return withArgs ? new Function('args', code) : new Function(code);
}

async function handle(m) {
  switch (m.cmd) {
    case 'ping':
      return { t: Date.now() };
    case 'tabs':
      return (await browser.tabs.query({})).map(t => ({ id: t.id, url: t.url, title: t.title, active: t.active, status: t.status }));
    case 'open': {
      const tab = await browser.tabs.create({ url: m.url, active: m.active !== false });
      return { id: tab.id };
    }
    case 'nav':
      await browser.tabs.update(m.tabId ?? (await activeTabId()), { url: m.url });
      return true;
    case 'close':
      await browser.tabs.remove(m.tabId ?? (await activeTabId()));
      return true;
    case 'activate':
      await browser.tabs.update(m.tabId, { active: true });
      return true;
    case 'eval': {
      const tabId = m.tabId ?? (await activeTabId());
      const hasArgs = m.args !== undefined && m.args !== null;
      const injections = await browser.scripting.executeScript({
        target: { tabId, frameIds: m.frameIds ?? [0] },
        world: m.world ?? 'ISOLATED',
        func: toFunction(m.code, hasArgs),
        args: hasArgs ? [m.args] : [],
      });
      return injections.map(i => ({ ok: true, value: i.result }));
    }
    case 'shot':
      return browser.tabs.captureTab(m.tabId ?? (await activeTabId()), { format: 'png' });
    case 'cookies':
      return browser.cookies.getAll(m.filter ?? {});
    case 'cookie-set':
      return Promise.all((m.items || []).map(async it => {
        const c = await browser.cookies.set({ url: it.url || 'https://store.epicgames.com/', name: it.name, value: it.value, ...(it.extra || {}) });
        return c ? c.name : null;
      }));
    case 'cookie-remove':
      return Promise.all((m.items || []).map(async it => {
        const c = await browser.cookies.remove({ name: it.name, url: it.url || 'https://store.epicgames.com/' });
        return c ? c.name : null;
      }));
    default:
      throw new Error('unknown cmd ' + m.cmd);
  }
}

function onCommand(m) {
  if (!m || typeof m.id !== 'number') return; // keep-alive pings carry no id
  handle(m).then(
    result => port && port.postMessage({ id: m.id, result }),
    error => port && port.postMessage({ id: m.id, error: String((error && error.message) || error) }),
  );
}

// One port only: each connectNative() starts its own host process, and with two of them the
// replies can go to the host no client is connected to. This page lives as long as the browser.
connect();
