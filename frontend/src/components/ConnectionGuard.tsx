import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { get } from "../http";
import { t } from "../i18n";
import { Button } from "./Button";
import { PosterBackground } from "./ui";

/** يكتشف انقطاع الخادم المحلي ويغطي الشاشة؛ لا يُعلن نجاح أي عملية غير مؤكدة. */
export function ConnectionGuard({ children }: { children: ReactNode }) {
  const [down, setDown] = useState<string | null>(null);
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
