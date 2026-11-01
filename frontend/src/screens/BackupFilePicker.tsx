import { useState } from "react";
import { Button } from "../components/Button";
import { Field, InlineError } from "../components/ui";
import { bytes, dateTime } from "../format";
import { chooseBackupFile, hasNativePicker } from "../filepicker";
import { HttpError, post } from "../http";
import { t } from "../i18n";
import type { BackupSummary } from "../types";

/** اختيار ملف نسخة ثم قراءة manifest (لا عبارة بعد). */
export function BackupFilePicker({
  onInspected,
}: {
  onInspected: (path: string, s: BackupSummary) => void;
}) {
  const [path, setPath] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inspect = async (p: string) => {
    if (!p.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const s = await post<BackupSummary>("/api/backup/inspect/", { path: p.trim() });
      onInspected(p.trim(), s);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="stack">
      {hasNativePicker() && (
        <Button
          variant="primary"
          onClick={async () => {
            const p = await chooseBackupFile();
            if (p) {
              setPath(p);
              inspect(p);
            }
          }}
        >
          {t("file.choose")}
        </Button>
      )}
      <Field
        label={t("file.path")}
        className="ltr"
        value={path}
        onChange={(e) => setPath(e.target.value)}
      />
      <Button onClick={() => inspect(path)} disabled={busy || !path.trim()}>
        {t("common.next")}
      </Button>
      <InlineError message={error} />
    </div>
  );
}

export function BackupSummaryCard({ s }: { s: BackupSummary }) {
  return (
    <dl className="facts">
      <dt>{t("inspect.store")}</dt>
      <dd>{s.store_name}</dd>
      <dt>{t("inspect.date")}</dt>
      <dd className="ltr">{dateTime(s.created_at)}</dd>
      <dt>{t("inspect.last")}</dt>
      <dd className="ltr">#{s.last_sequence}</dd>
      <dt>{t("inspect.version")}</dt>
      <dd className="ltr">{s.app_version}</dd>
      <dt>{t("backup.size")}</dt>
      <dd className="ltr">{bytes(s.size_bytes)}</dd>
    </dl>
  );
}
