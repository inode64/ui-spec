/** @import { UISpec, UISpecOptions } from '@inode64/ui-spec' */

/** @type {Promise<unknown> | undefined} */
let loading;

/**
 * Load the same inspector as the classic script, once per page. Keeping the
 * import inside the function also lets server-rendered apps import this module.
 * @param {UISpecOptions} [options]
 * @returns {Promise<UISpec>}
 */
export async function initUISpec(options = {}) {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    throw new Error('Call initUISpec in the browser after the page mounts.');
  }
  if (!window.UISpec && !loading) {
    window.UISpecConfig = { ...window.UISpecConfig, ...options };
    loading = import('../skills/ui-spec/scripts/ui-spec-overlay.js');
    // Let a later call try again after a failed download.
    loading.catch(() => {
      loading = undefined;
    });
  }
  await loading;
  // The inspector has set it by the time its module finishes loading.
  const api = /** @type {UISpec} */ (window.UISpec);
  await api.ready;
  return api;
}
