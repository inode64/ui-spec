import type { UISpec, UISpecOptions } from './index.js';

// What the inspector and the modules around it read from the page. The package does not publish this file: an
// application that types window.UISpec declares it for itself.
interface HtmlPolicy {
  createHTML(html: string): string;
}

// What ui-spec.py puts in front of ui-spec-browser.js in the extension of open.
interface BrowserSettings {
  sites: { browser: string[]; development?: string[] };
  exclude: string[];
  panel: 'open' | 'collapsed';
  // Only in the service worker.
  endpoint: string;
  key: string;
}

// The messages between the inspector and the service worker of that extension.
interface BridgeRequest {
  page: string;
  revision: string;
  // Only to save.
  body?: string | undefined;
}
interface BridgeReply {
  status: number;
  body: string;
}
type BridgeListener = (
  message: BridgeRequest,
  sender: { id?: string; frameId?: number; origin?: string },
  reply: (answer: BridgeReply) => void
) => boolean;

declare global {
  var uiSpecBrowser: BrowserSettings;
  // The inspector as a function, with the fetch that it has to use.
  var startOverlay: (fetch: (url: URL, options: RequestInit) => Promise<Response>) => void;
  // The part of the extension API that the bridge uses.
  var chrome: {
    runtime: {
      id: string;
      onInstalled: { addListener(listener: () => void): void };
      onMessage: { addListener(listener: BridgeListener): void };
      sendMessage(message: BridgeRequest): Promise<BridgeReply>;
    };
  };
  interface Window {
    UISpec?: UISpec;
    UISpecConfig?: UISpecOptions;
    // TypeScript does not declare Trusted Types yet. innerHTML takes their values as if they were strings.
    trustedTypes?: { createPolicy(name: string, rules: HtmlPolicy): HtmlPolicy };
  }
}
