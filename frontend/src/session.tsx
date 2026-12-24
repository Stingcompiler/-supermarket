import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useState,
  type ReactNode,
} from "react";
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
  // قبل الرسم أيضاً: وإلا ومض المظهر الفاتح لحظة لمن اختار الداكن
  useLayoutEffect(() => applyTheme(theme), [theme]);

  // إعادة إنشاء الشجرة فقط حين تتغير اللغة مع تغيّر الهوية (بدء التحميل، الدخول، الخروج):
  // لا شيء جارٍ يُفقد. أما تبديل الموظف نفسه للغته فيعيد الرسم في مكانه (المستهلكون للجلسة
  // يُعاد رسمهم)، فلا تُمسح سلة ولا نموذج (وثيقة التصميم 11.11).
  const userId = user?.id ?? null;
  const [boundary, setBoundary] = useState({ lang, userId, n: 0 });
  if (lang !== boundary.lang || userId !== boundary.userId) {
    const sameUserSwitch = lang !== boundary.lang && userId !== null && userId === boundary.userId;
    const remount = lang !== boundary.lang && !sameUserSwitch;
    setBoundary({ lang, userId, n: remount ? boundary.n + 1 : boundary.n });
  }
  const boundaryKey = boundary.n;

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
      <LangBoundary key={boundaryKey}>{children}</LangBoundary>
    </Ctx.Provider>
  );
}

/** للمكونات التي قد تُرسم خارج المزوّد (مثل شاشات البوستر في الاختبارات). */
function LangBoundary({ children }: { children: ReactNode }) {
  return <>{children}</>;
}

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
