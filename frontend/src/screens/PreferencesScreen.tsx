import { useState } from "react";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { FilterPills, InlineError } from "../components/ui";
import { HttpError, patch } from "../http";
import { t } from "../i18n";
import { useSession } from "../session";
import type { User } from "../types";

type Lang = "ar" | "en";
type Theme = "system" | "light" | "dark";

/** اللغة والمظهر لكل موظف (وثيقة التصميم 9 و11). يُحفظان له ويُطبَّقان فوراً. */
export function PreferencesScreen() {
  const { user, setUser, readOnly } = useSession();
  const [lang, setLangPref] = useState<Lang>((user?.language as Lang) ?? "ar");
  const [theme, setTheme] = useState<Theme>(user?.theme ?? "system");
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setError(null);
    try {
      const r = await patch<{ user: User }>("/api/auth/me/", { language: lang, theme });
      setUser(r.user);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  return (
    <AppShell title={t("prefs.title")}>
      <section className="card stack">
        <h2 className="card-title">{t("prefs.language")}</h2>
        <FilterPills
          value={lang}
          onChange={setLangPref}
          options={[
            { value: "ar", label: "العربية" },
            { value: "en", label: "English" },
          ]}
        />
        <h2 className="card-title">{t("prefs.theme")}</h2>
        <FilterPills
          value={theme}
          onChange={setTheme}
          options={[
            { value: "system", label: t("prefs.theme.system") },
            { value: "light", label: t("prefs.theme.light") },
            { value: "dark", label: t("prefs.theme.dark") },
          ]}
        />
        <p className="hint">{readOnly ? t("prefs.readerHint") : t("prefs.hint")}</p>
        <InlineError message={error} />
        <div className="row-end">
          <Button variant="primary" disabled={readOnly} onClick={save}>
            {t("common.save")}
          </Button>
        </div>
      </section>
    </AppShell>
  );
}
