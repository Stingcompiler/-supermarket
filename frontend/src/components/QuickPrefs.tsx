/** تبديل سريع للغة والمظهر من الرأس (وثيقة التصميم 8: «لغة» في رأس نقطة البيع).
 * يُحفظ للموظف؛ في وضع المدير (قراءة فقط) يُطبَّق محلياً دون حفظ. لا يمس السلة ولا النماذج. */
import { useState } from "react";
import { HttpError, patch } from "../http";
import { getLang, t } from "../i18n";
import { useSession } from "../session";
import type { User } from "../types";

export function QuickPrefs() {
  const { user, setUser, readOnly } = useSession();
  const [busy, setBusy] = useState(false);
  if (!user) return null;
  const lang = getLang();
  const dark = document.documentElement.dataset.theme === "dark";

  const apply = async (changes: Partial<Pick<User, "language" | "theme">>) => {
    if (readOnly) {
      setUser({ ...user, ...changes });
      return;
    }
    setBusy(true);
    try {
      const r = await patch<{ user: User }>("/api/auth/me/", changes);
      setUser(r.user);
    } catch (err) {
      if (!(err instanceof HttpError)) throw err;
      setUser({ ...user, ...changes }); // يُطبَّق ولو تعذّر الحفظ
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="quick-prefs">
      <button
        type="button"
        className="btn"
        data-variant="text"
        data-size="sm"
        disabled={busy}
        lang={lang === "ar" ? "en" : "ar"}
        aria-label={t("prefs.language")}
        onClick={() => apply({ language: lang === "ar" ? "en" : "ar" })}
      >
        {lang === "ar" ? "English" : "العربية"}
      </button>
      <button
        type="button"
        className="btn"
        data-variant="text"
        data-size="sm"
        disabled={busy}
        aria-label={t("prefs.theme")}
        aria-pressed={dark}
        onClick={() => apply({ theme: dark ? "light" : "dark" })}
      >
        {dark ? t("prefs.theme.light") : t("prefs.theme.dark")}
      </button>
    </div>
  );
}
