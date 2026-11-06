import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { get, RESTART_REQUIRED_EVENT } from "../http";
import { t } from "../i18n";
import { Button } from "./Button";
import { PosterBackground } from "./ui";

/** يكتشف انقطاع الخادم المحلي ويغطي الشاشة؛ لا يُعلن نجاح أي عملية غير مؤكدة. ويغطيها كذلك حين
 * يطلب الخادم إعادة التشغيل: بعد استعادة ناجحة (تشغيل جديد على المستعادة) أو بعد استعادة لم يكتمل
 * الرجوع عنها (N-025): لا عملية قبل ذلك. النجاح لا يُسمّى فشلاً (5-Z2). */
export function ConnectionGuard({ children }: { children: ReactNode }) {
  const [down, setDown] = useState<string | null>(null);
  const [restart, setRestart] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const failures = useRef(0);

  const check = useCallback(async () => {
    try {
      await get("/health/");
      failures.current = 0;
      setDown(null);
    } catch (err) {
      failures.current += 1;
      if (failures.current >= 2) setDown(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    const timer = setInterval(check, 3000);
    return () => clearInterval(timer);
  }, [check]);

  useEffect(() => {
    const onRestart = (e: Event) =>
      setRestart((e as CustomEvent<unknown>).detail === "restored" ? "restored" : "recovery");
    window.addEventListener(RESTART_REQUIRED_EVENT, onRestart);
    return () => window.removeEventListener(RESTART_REQUIRED_EVENT, onRestart);
  }, []);

  if (restart) {
    return (
      <PosterBackground>
        <h1 className="poster-title">{t("restart.title")}</h1>
        <p className="poster-sub">
          {t(restart === "restored" ? "restart.body_restored" : "restart.body")}
        </p>
      </PosterBackground>
    );
  }
  if (!down) return <>{children}</>;
  const copy = async () => {
    const report = JSON.stringify(
      { at: new Date().toISOString(), error: down, path: location.pathname },
      null,
      2,
    );
    try {
      await navigator.clipboard.writeText(report);
      setNote(t("offline.copied"));
    } catch {
      setNote(report);
    }
  };
  return (
    <PosterBackground>
      <h1 className="poster-title">{t("offline.title")}</h1>
      <p className="poster-sub">{t("offline.body")}</p>
      <div className="row">
        <Button
          variant="primary"
          onClick={() => {
            failures.current = 1;
            check();
          }}
        >
          {t("offline.retry")}
        </Button>
        <Button onClick={copy}>{t("offline.copy")}</Button>
      </div>
      {note && <pre className="ltr poster-note">{note}</pre>}
    </PosterBackground>
  );
}
