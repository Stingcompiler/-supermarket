/** المظهر: فاتح أو داكن من نفس الرموز (tokens.css)، أو اتباع النظام. الطباعة بيضاء دائماً. */
export type ThemePref = "system" | "light" | "dark";

let media: MediaQueryList | null = null;
let listener: (() => void) | null = null;

function resolve(pref: ThemePref): "light" | "dark" {
  if (pref !== "system") return pref;
  return typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

export function applyTheme(pref: ThemePref): void {
  const root = document.documentElement;
  root.dataset.theme = resolve(pref);
  if (media && listener) media.removeEventListener?.("change", listener);
  media = null;
  listener = null;
  if (pref === "system" && window.matchMedia) {
    media = window.matchMedia("(prefers-color-scheme: dark)");
    listener = () => {
      root.dataset.theme = resolve("system");
    };
    media.addEventListener?.("change", listener);
  }
}
