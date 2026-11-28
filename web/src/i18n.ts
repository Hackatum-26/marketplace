// Per the README: every UI string is an i18n key. Only English is kept
// current during the build; other locales are backfilled in one pass later.
import en from "./i18n/en.json";

const strings: Record<string, string> = en;

export function t(key: string, params: Record<string, string | number> = {}): string {
  const raw = strings[key];
  if (raw === undefined) return key;
  return raw.replace(/\{(\w+)\}/g, (_, name: string) =>
    params[name] === undefined ? `{${name}}` : String(params[name]),
  );
}
