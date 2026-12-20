import type { UISpec, UISpecOptions } from './index.js';

// What the inspector and the modules around it read from the page. The package does not publish this file: an
// application that types window.UISpec declares it for itself.
declare global {
  interface Window {
    UISpec?: UISpec;
    UISpecConfig?: UISpecOptions;
  }
}
