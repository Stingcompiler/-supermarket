import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { Field, InlineError, PosterBackground } from "../components/ui";
import { dateTime } from "../format";
import { HttpError, post } from "../http";
import { t } from "../i18n";
import { useSession } from "../session";
import type { BackupSummary, User } from "../types";
import { BackupFilePicker, BackupSummaryCard } from "./BackupFilePicker";

export function ReaderOpenScreen() {
  const navigate = useNavigate();
  const { refresh, setUser } = useSession();
  const [picked, setPicked] = useState<{ path: string; s: BackupSummary } | null>(null);
  const [phrase, setPhrase] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [older, setOlder] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const open = async (confirmOlder = false) => {
    if (!picked) return;
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ user: User | null }>(
        "/api/reader/open/",
        { path: picked.path, phrase, confirm_older: confirmOlder },
        undefined,
        120000,
      );
      setPhrase("");
      setUser(r.user);
      await refresh();
      navigate("/dashboard");
    } catch (err) {
      if (err instanceof HttpError && err.code === "older_backup") {
        const newer = err.body.newer as { created_at?: string } | undefined;
        setOlder(newer?.created_at ?? "");
        return;
      }
      setError(
        err instanceof HttpError
          ? err.code === "wrong_key"
            ? t("phrase.wrong")
            : err.message
          : String(err),
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <PosterBackground>
      <div className="glass-card wizard">
        <h1 className="wizard-title">{t("backup.openReader")}</h1>
        <p>{t("backup.openReaderHint")}</p>
        {!picked ? (
          <BackupFilePicker
            onInspected={(path, s) => {
              setPicked({ path, s });
              setOlder(null); // تحذير «أقدم» يخص الملف الذي أظهره وحده
              setError(null);
            }}
          />
        ) : (
          <div className="stack">
            <BackupSummaryCard s={picked.s} />
            {!picked.s.compatible && <Alert tone="danger" title={t("inspect.incompatible")} />}
            <Field
              label={t("phrase.label")}
              className="ltr"
              autoComplete="off"
              value={phrase}
              autoFocus
              onChange={(e) => setPhrase(e.target.value)}
            />
            <InlineError message={error} />
            {older !== null && (
              <Alert tone="warning" title={t("reader.olderWarning")}>
                {older && <span className="ltr">{dateTime(older)}</span>}
              </Alert>
            )}
            <div className="row-end">
              <Button
                onClick={() => {
                  setPicked(null);
                  setOlder(null);
                  setError(null);
                }}
                disabled={busy}
              >
                {t("common.back")}
              </Button>
              {older !== null ? (
                <Button
                  variant="danger"
                  onClick={() => void open(true)}
                  disabled={busy || !picked.s.compatible || !phrase.trim()}
                >
                  {busy ? t("reader.opening") : t("reader.openAnyway")}
                </Button>
              ) : (
                <Button
                  variant="primary"
                  onClick={() => void open()}
                  disabled={busy || !picked.s.compatible || !phrase.trim()}
                >
                  {busy ? t("reader.opening") : t("reader.open")}
                </Button>
              )}
            </div>
          </div>
        )}
        <Button variant="text" onClick={() => navigate(-1)}>
          {t("common.back")}
        </Button>
      </div>
    </PosterBackground>
  );
}
