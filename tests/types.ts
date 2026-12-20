// Compiled by `npm run lint` and never run. It uses the declarations as an application does, through the package
// name, so it fails when they stop describing this use or when the package no longer resolves to them.
import { initUISpec, type Spec, type UISpecOptions } from '@inode64/ui-spec';

const options: UISpecOptions = {
  endpoint: 'http://127.0.0.1:4790/ui-spec',
  page: () => '/cart',
  breakpoints: { tablet: 600, desktop: 960 },
  seed: { elements: { pay: { selector: '#pay', devices: { mobile: 'Full width' } } } }
};
const inspector = await initUISpec(options);
if (inspector.error) throw new Error(inspector.error);
inspector.open();

export const page: Spec = inspector.data;
export const prompts: string[] = Object.keys(page.elements).map(key => inspector.prompt(key));

// @ts-expect-error A document carries version 1 and no other.
export const future: Spec = { ...page, version: 2 };
// @ts-expect-error The devices are the five that the format names.
export const watch: Spec = { ...page, elements: { pay: { selector: '#pay', devices: { watch: 'Hidden' } } } };
