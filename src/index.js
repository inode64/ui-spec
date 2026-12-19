let loading;

/**
 * Load the same inspector as the classic script, once per page. Keeping the
 * import inside the function also lets server-rendered apps import this module.
 */
export async function initUISpec(options = {}) {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    throw new Error('Call initUISpec in the browser after the page mounts.');
  }
  if (!window.UISpec && !loading) {
    window.UISpecConfig = { ...window.UISpecConfig, ...options };
    loading = import('../skills/ui-spec/scripts/ui-spec-overlay.js');
  }
  await loading;
  const api = window.UISpec;
  await api.ready;
  return api;
}
