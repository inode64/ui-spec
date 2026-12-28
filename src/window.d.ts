import type { UISpec, UISpecOptions } from './index.js';

// What the inspector and the modules around it read from the page. The package does not publish this file: an
// application that types window.UISpec declares it for itself.
interface HtmlPolicy {
  createHTML(html: string): string;
}

declare global {
  interface Window {
    UISpec?: UISpec;
    UISpecConfig?: UISpecOptions;
    // TypeScript does not declare Trusted Types yet. innerHTML takes their values as if they were strings.
    trustedTypes?: { createPolicy(name: string, rules: HtmlPolicy): HtmlPolicy };
  }
}
