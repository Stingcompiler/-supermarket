import ar from "./ar.json";
import en from "./en.json";

export type Lang = "ar" | "en";
export type MessageKey = keyof typeof ar;

// الإنجليزية كاملة في المرحلة 6؛ حتى ذلك الحين المفتاح الناقص يعود إلى العربية.
const catalogs: Record<Lang, Partial<Record<MessageKey, string>>> = { ar, en };

let current: Lang = "ar";

export function setLang(lang: Lang): void {
  current = lang;
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
}

export function getLang(): Lang {
  return current;
}

export function t(key: MessageKey): string {
  return catalogs[current][key] ?? ar[key] ?? key;
}

/** الأرقام غربية دائماً، في اللغتين. */
export function formatNumber(n: number): string {
  return new Intl.NumberFormat("en-US").format(n);
}
