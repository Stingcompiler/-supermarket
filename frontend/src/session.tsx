import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { get, HttpError, post } from "./http";
import { setLang, type Lang } from "./i18n";
import { applyTheme, type ThemePref } from "./theme";
import type { AppStatus, User } from "./types";

interface SessionValue {
  status: AppStatus | null;
  user: User | null;
  loading: boolean;
  readOnly: boolean;
  refresh: () => Promise<void>;
  setUser: (u: User | null) => void;
  logout: () => Promise<void>;
}

const Ctx = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const st = await get<AppStatus>("/api/status/");
      setStatus(st);
      try {
        const me = await get<{ user: User }>("/api/auth/me/");
        setUser(me.user);
      } catch (err) {
        if (err instanceof HttpError && (err.status === 401 || err.status === 403)) setUser(null);
        else throw err;
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh().catch(() => setLoading(false));
  }, [refresh]);

  const logout = useCallback(async () => {
    await post("/api/auth/logout/");
    setUser(null);
  }, []);

  // لغة الموظف إن دخل، وإلا لغة المتجر الافتراضية (شاشة الدخول). تُطبَّق قبل الرسم.
  const lang: Lang = user?.language === "en" || (!user && status?.language === "en") ? "en" : "ar";
  const theme = (user?.theme ?? "system") as ThemePref;
  setLang(lang);
  useEffect(() => applyTheme(theme), [theme]);

  return (
    <Ctx.Provider
      value={{
        status,
        user,
        loading,
        readOnly: status?.mode === "reader",
        refresh,
        setUser,
        logout,
      }}
    >
      {/* تبديل اللغة يعيد رسم الشجرة كاملة بالنصوص والاتجاه الجديدين */}
      <LangBoundary key={lang}>{children}</LangBoundary>
    </Ctx.Provider>
  );
}

function LangBoundary({ children }: { children: ReactNode }) {
  return <>{children}</>;
}

/** للمكونات التي قد تُرسم خارج المزوّد (مثل شاشات البوستر في الاختبارات). */
export function useOptionalSession(): SessionValue | null {
  return useContext(Ctx);
}

export function useSession(): SessionValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("SessionProvider missing");
  return v;
}

export function isSupervisor(u: User | null): boolean {
  return u?.role === "owner" || u?.role === "manager";
}

export function canSell(u: User | null): boolean {
  return u?.role === "owner" || u?.role === "manager" || u?.role === "cashier";
}

/** صلاحية من مصفوفة الخادم (للإخفاء فقط؛ الفرض في الخادم). */
export function can(u: User | null, code: string): boolean {
  return !!u && (u.role === "owner" || (u.perms ?? []).includes(code));
}
