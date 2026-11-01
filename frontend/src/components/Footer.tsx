import { useEffect, useState } from "react";
import { dateTime } from "../format";
import { get } from "../http";
import { t } from "../i18n";

interface FooterState {
  db: boolean | null;
  printer: boolean | null;
  lastBackup: string | null | undefined;
}

/** ثلاث حالات منفصلة (لا مؤشر «متصل» عام) + التوقيع الثابت خارج كل تخصيص. */
export function Footer({ showStatus = false }: { showStatus?: boolean }) {
  const [s, setS] = useState<FooterState>({ db: null, printer: null, lastBackup: undefined });

  useEffect(() => {
    if (!showStatus) return;
    let alive = true;
    const load = async () => {
      const [health, printer, backup] = await Promise.allSettled([
        get<{ db_ok: boolean }>("/health/"),
        get<{ printer_id: string }>("/api/settings/printer/"),
        get<{ last_success: { at: string } | null }>("/api/backup/status/"),
      ]);
      if (!alive) return;
      setS({
        db: health.status === "fulfilled" ? health.value.db_ok : false,
        printer: printer.status === "fulfilled" ? !!printer.value.printer_id : null,
        lastBackup:
          backup.status === "fulfilled" ? (backup.value.last_success?.at ?? null) : undefined,
      });
    };
    load();
    const timer = setInterval(load, 30000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [showStatus]);

  return (
    <footer className="app-footer" data-testid="signature">
      {showStatus && (
        <div className="footer-status">
          <span>
            <span
              className="status-dot"
              data-tone={s.db ? "success" : s.db === false ? "danger" : "neutral"}
            />
            {t("footer.db")}: {s.db === false ? t("footer.dbFail") : t("footer.dbOk")}
          </span>
          <span>
            <span className="status-dot" data-tone={s.printer ? "success" : "warning"} />
            {t("footer.printer")}: {s.printer ? t("footer.printerSet") : t("footer.printerNone")}
          </span>
          <span>
            <span className="status-dot" data-tone={s.lastBackup ? "success" : "warning"} />
            {t("footer.backup")}:{" "}
            <span className="ltr">
              {s.lastBackup ? dateTime(s.lastBackup) : t("footer.backupNever")}
            </span>
          </span>
        </div>
      )}
      <span className="footer-signature">{t("app.signature")}</span>
    </footer>
  );
}
