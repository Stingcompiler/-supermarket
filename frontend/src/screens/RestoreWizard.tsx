import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { Field, InlineError, PosterBackground } from "../components/ui";
import { HttpError, post } from "../http";
import { t } from "../i18n";
import { useSession } from "../session";
import type { BackupSummary } from "../types";
import { BackupFilePicker, BackupSummaryCard } from "./BackupFilePicker";

type Step = 1 | 2 | 3 | 4 | 5;

export function RestoreWizard() {
  const navigate = useNavigate();
  const { status, user } = useSession();
  const [step, setStep] = useState<Step>(1);
  const [picked, setPicked] = useState<{ path: string; s: BackupSummary } | null>(null);
  const [phrase, setPhrase] = useState("");
  const [confirmName, setConfirmName] = useState("");
  const [result, setResult] = useState<{ safety_copy: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const storeExists = !!status?.setup_completed;
  if (storeExists && user?.role !== "owner") {
    return (
      <PosterBackground>
        <div className="glass-card wizard">
          <Alert tone="danger" title={t("restore.ownerOnly")} />
          <Button onClick={() => navigate(-1)}>{t("common.back")}</Button>
        </div>
      </PosterBackground>
    );
  }

  const run = async () => {
    if (!picked) return;
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ safety_copy: string }>(
        "/api/restore/",
        {
          path: picked.path,
          phrase,
          confirm_store_name: confirmName,
          allow_other_store: !picked.s.same_store,
        },
        undefined,
        300000,
      );
      setPhrase("");
      setResult(r);
      setStep(5);
    } catch (err) {
      if (err instanceof HttpError && err.code === "wrong_key") {
        setError(t("phrase.wrong"));
        setStep(2);
      } else setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const steps = [
    "restore.step.file",
    "restore.step.phrase",
    "restore.step.review",
    "restore.step.confirm",
    "restore.step.result",
  ] as const;
  return (
    <PosterBackground>
      <div className="glass-card wizard" data-tone="danger">
        <h1 className="wizard-title">{t("restore.title")}</h1>
        <ol className="wizard-steps">
          {steps.map((s, i) => (
            <li key={s} data-state={i + 1 < step ? "done" : i + 1 === step ? "current" : "todo"}>
              <span className="ltr">{i + 1}</span> {t(s)}
            </li>
          ))}
        </ol>
        {step === 1 && (
          <BackupFilePicker
            onInspected={(path, s) => {
              setPicked({ path, s });
              setStep(2);
            }}
          />
        )}
        {step === 2 && picked && (
          <div className="stack">
            <BackupSummaryCard s={picked.s} />
            {!picked.s.compatible && <Alert tone="danger" title={t("inspect.incompatible")} />}
            <Field
              label={t("phrase.label")}
              className="ltr"
              autoComplete="off"
              autoFocus
              value={phrase}
              onChange={(e) => setPhrase(e.target.value)}
            />
            <InlineError message={error} />
            <div className="row-end">
              <Button onClick={() => setStep(1)}>{t("common.back")}</Button>
              <Button
                variant="primary"
                disabled={!phrase.trim() || !picked.s.compatible}
                onClick={() => setStep(3)}
              >
                {t("common.next")}
              </Button>
            </div>
          </div>
        )}
        {step === 3 && picked && (
          <div className="stack">
            <BackupSummaryCard s={picked.s} />
            {!picked.s.same_store && <Alert tone="warning" title={t("inspect.otherStore")} />}
            <Alert tone="danger" title={t("restore.willReplace")}>
              <p>{t("restore.willSave")}</p>
            </Alert>
            <div className="row-end">
              <Button onClick={() => setStep(2)}>{t("common.back")}</Button>
              <Button variant="danger" onClick={() => setStep(4)}>
                {t("common.next")}
              </Button>
            </div>
          </div>
        )}
        {step === 4 && picked && (
          <div className="stack">
            <p>
              {t("inspect.store")}: <strong>{picked.s.store_name}</strong>
            </p>
            <Field
              label={t("restore.typeName")}
              value={confirmName}
              autoFocus
              onChange={(e) => setConfirmName(e.target.value)}
            />
            <InlineError message={error} />
            <div className="row-end">
              <Button onClick={() => setStep(3)} disabled={busy}>
                {t("common.back")}
              </Button>
              <Button
                variant="danger"
                onClick={run}
                disabled={busy || confirmName.trim() !== picked.s.store_name.trim()}
              >
                {busy ? t("restore.running") : t("restore.go")}
              </Button>
            </div>
          </div>
        )}
        {step === 5 && result && (
          <div className="stack">
            <Alert tone="success" title={t("restore.done")}>
              <p>{t("restore.restart")}</p>
              {result.safety_copy && (
                <p>
                  {t("restore.safety")} <span className="ltr">{result.safety_copy}</span>
                </p>
              )}
            </Alert>
          </div>
        )}
        {step < 5 && (
          <Button variant="text" onClick={() => navigate(-1)} disabled={busy}>
            {t("common.cancel")}
          </Button>
        )}
      </div>
    </PosterBackground>
  );
}
