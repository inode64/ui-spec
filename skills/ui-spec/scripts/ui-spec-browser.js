/** @import { UISpec } from '@inode64/ui-spec' */

// The launcher supplies the session key only in the worker's copy.
const { sites, exclude, panel, endpoint, key } = globalThis.uiSpecBrowser;
// Chromium can open the same address for different spellings, such as a URL with or without the default port.
const live = new Set(sites.browser.map(site => new URL(site).href));
const development = (sites.development ?? []).filter(site => !live.has(new URL(site).href));
const addresses = [...sites.browser, ...development];
const origins = addresses.map(site => new URL(site).origin);
const { runtime } = globalThis.chrome;
const auth =
  /\/(?:login|log-in|signin|sign-in|register|signup|sign-up|logout|oidc|oauth2?|sso|2fa|mfa|totp|reset-password)(?:\/|$)/i;

function allowed(/** @type {URL | Location} */ url) {
  if (!origins.includes(url.origin)) return false;
  let path;
  try {
    path = decodeURIComponent(url.pathname);
  } catch {
    return false;
  }
  return !auth.test(path) && !exclude.some(prefix => path === prefix || path.startsWith(`${prefix}/`));
}

function service() {
  /** @type {RequestInit} */
  const options = { credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer' };
  const headers = { 'X-UI-Spec-Session': key };
  runtime.onInstalled.addListener(() => fetch(`${endpoint}/ready`, { ...options, headers }));
  runtime.onMessage.addListener(({ page, revision, body }, sender, reply) => {
    // After pushState, sender.url can still name the login document. The content script checks the live path.
    if (sender.id !== runtime.id || sender.frameId !== 0 || !origins.includes(sender.origin ?? '')) return false;
    const url = new URL(endpoint);
    url.searchParams.set('page', page);
    /** @type {RequestInit} */
    const request = { ...options, headers };
    if (body !== undefined) {
      url.searchParams.set('revision', revision);
      request.method = 'POST';
      request.headers = { ...headers, 'Content-Type': 'application/json' };
      request.body = body;
    }
    fetch(url, request)
      .then(async response => reply({ status: response.status, body: await response.text() }))
      .catch(() => reply({ status: 503, body: JSON.stringify({ error: 'UI Spec server unavailable' }) }));
    return true;
  });
}

/**
 * @param {URL} url
 * @param {RequestInit} options
 */
async function request(url, options) {
  if (!allowed(location)) throw new Error('Inspector disabled on this page');
  const parameter = (/** @type {string} */ name) => url.searchParams.get(name) ?? '';
  const { status, body } = await runtime.sendMessage({
    page: parameter('page'),
    revision: parameter('revision'),
    // The inspector sends its document as text.
    body: /** @type {string | undefined} */ (options.body)
  });
  return new Response(body, { status });
}

function siteMenu() {
  const menu = document.createElement('select');
  menu.ariaLabel = 'Site';
  menu.style.cssText = 'grid-column:1/-1;margin-top:4px';
  // The first option only names the current site. Its own address stays in the list, to go back to it.
  const current = new Option(location.origin, '', true, true);
  current.disabled = current.hidden = true;
  menu.append(current);
  // Actions on the live site are real, so the list tells it apart from a development server.
  for (const { label, list } of [
    { label: 'Browser', list: sites.browser },
    { label: 'Development', list: development }
  ]) {
    if (!list.length) continue;
    const group = document.createElement('optgroup');
    group.label = label;
    group.append(...list.map(site => new Option(site)));
    menu.append(group);
  }
  // On a closed list, every arrow or letter changes the site while the browser handles the key. The inspector stops
  // the keys of its panel on the window, so this listens there before it starts.
  let stepping = false;
  for (const type of ['keydown', 'keypress']) {
    addEventListener(
      type,
      () => {
        stepping = true;
        setTimeout(() => {
          stepping = false;
        });
      },
      true
    );
  }
  menu.addEventListener('change', () => {
    // The page can change the options, so they only give the position of a configured address.
    const site = addresses[menu.selectedIndex - 1];
    // The inspector asks before it loses unsaved changes, and the answer can be to stay.
    menu.selectedIndex = 0;
    // Leaving at the first arrow would never reach the next site. Space opens the list, and there Enter chooses.
    if (site && !stepping) location.assign(site);
  });
  return menu;
}

function inspect() {
  // Chromium match patterns do not distinguish ports. Check the exact origin before mounting.
  if (!origins.includes(location.origin)) return;
  const findHost = () => document.getElementById('uispec-host');
  let host = /** @type {HTMLElement | null} */ (null);
  // The panel that the page includes. The dialog of a web component can hide it from the document later.
  let other = /** @type {HTMLElement | null} */ (null);
  function update() {
    const enabled = allowed(location);
    if (!host) other ??= findHost();
    if (host) {
      // The inspector is there once its host is.
      if (!enabled) /** @type {UISpec} */ (window.UISpec).close();
      host.style.display = enabled ? '' : 'none';
    } else if (enabled && !other) {
      window.UISpecConfig = { endpoint: '/ui-spec' };
      const menu = addresses.length > 1 && siteMenu();
      globalThis.startOverlay(request);
      host = findHost();
      if (menu) host?.shadowRoot?.querySelector('.ph')?.append(menu);
      if (panel === 'open') /** @type {UISpec} */ (window.UISpec).open();
    }
  }
  update();
  window.navigation?.addEventListener('currententrychange', update);
  addEventListener('pageshow', update);
}

if (typeof document === 'undefined') service();
else inspect();
