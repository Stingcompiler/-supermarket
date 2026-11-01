import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { Field, InlineError, PosterBackground } from "../components/ui";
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
  const [busy, setBusy] = useState(false);
  const open = async () => {
    if (!picked) return;
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ user: User | null }>(
        "/api/reader/open/",
        { path: picked.path, phrase },
        undefined,
        120000,
      );
      setPhrase("");
      setUser(r.user);
      await refresh();
      navigate("/dashboard");
    } catch (err) {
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
          <BackupFilePicker onInspected={(path, s) => setPicked({ path, s })} />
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
            <div className="row-end">
              <Button onClick={() => setPicked(null)} disabled={busy}>
                {t("common.back")}
              </Button>
              <Button
                variant="primary"
                onClick={open}
                disabled={busy || !picked.s.compatible || !phrase.trim()}
              >
                {busy ? t("reader.opening") : t("reader.open")}
              </Button>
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
