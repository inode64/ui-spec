export type Device = 'mobile' | 'tablet' | 'desktop' | 'touch' | 'print';
export interface Breakpoints {
  tablet: number;
  desktop: number;
}

export interface Before {
  description?: string | null;
  breakpoints?: Breakpoints | null;
  devices?: Partial<Record<Device, string | null>>;
}

export interface SpecElement {
  selector: string;
  view?: string;
  label?: string;
  description?: string;
  breakpoints?: Breakpoints;
  devices?: Partial<Record<Device, string>>;
  /** Permanent instructions the AI preserves across edits. */
  rules?: string[];
  /** Original values of edited fields. Null means the field was absent. */
  before?: Before;
  /** Pending actions that start from this element in the UI. */
  chat?: string[];
}

export interface Spec {
  version: 1;
  page: string;
  breakpoints?: Breakpoints;
  elements: Record<string, SpecElement>;
}

export type SpecInput = Pick<Spec, 'elements'> & Partial<Omit<Spec, 'elements'>>;
export interface UISpecOptions {
  page?: string | (() => string);
  breakpoints?: Breakpoints;
  endpoint?: string | null;
  ui?: boolean;
  seed?: SpecInput;
  specPath?: string;
}

export interface UISpec {
  readonly version: string;
  readonly ready: Promise<void>;
  readonly data: Spec;
  readonly project: Spec;
  readonly error: string | null;
  open(): void;
  close(): void;
  yaml(): string;
  prompt(key?: string): string;
}

export function initUISpec(options?: UISpecOptions): Promise<UISpec>;
