import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../components/Button";
import { Field, InlineError, PosterBackground } from "../components/ui";
import { HttpError, post } from "../http";
import { t } from "../i18n";
import { useSession } from "../session";
import type { User } from "../types";

type Step = 1 | 2 | 3 | 4;

export function SetupWizard() {
  const navigate = useNavigate();
  const { refresh, setUser } = useSession();
  const [step, setStep] = useState<Step>(1);
  const [store, setStore] = useState({ name: "", phone: "" });
  const [owner, setOwner] = useState({ name: "", username: "", password: "", password2: "" });
  const [phrase, setPhrase] = useState<{
    token: string;
    words: string[];
    positions: number[];
  } | null>(null);
  const [written, setWritten] = useState(false);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const start = async () => {
    setError(null);
    if (owner.password !== owner.password2) return setError(t("setup.passwordMismatch"));
    setBusy(true);
    try {
      const r = await post<{ token: string; phrase: string[]; confirm_positions: number[] }>(
        "/api/setup/start/",
        {
          store_name: store.name,
          store_phone: store.phone,
          owner_username: owner.username,
          owner_display_name: owner.name,
          owner_password: owner.password,
        },
      );
      setPhrase({ token: r.token, words: r.phrase, positions: r.confirm_positions });
      setStep(3);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const finish = async () => {
    if (!phrase) return;
    setError(null);
    setBusy(true);
    try {
      const r = await post<{ user: User }>("/api/setup/finish/", {
        token: phrase.token,
        words: answers,
      });
      setPhrase(null); // لا تبقى العبارة في الذاكرة بعد الإعداد
      setUser(r.user);
      await refresh();
      navigate("/dashboard");
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const steps = [
    "setup.step.store",
    "setup.step.owner",
    "setup.step.phrase",
    "setup.step.confirm",
  ] as const;
  return (
    <PosterBackground>
      <div className="glass-card wizard">
        <h1 className="wizard-title">{t("setup.title")}</h1>
        <ol className="wizard-steps">
          {steps.map((s, i) => (
            <li key={s} data-state={i + 1 < step ? "done" : i + 1 === step ? "current" : "todo"}>
              <span className="ltr">{i + 1}</span> {t(s)}
            </li>
          ))}
        </ol>
        {step === 1 && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              if (store.name.trim()) setStep(2);
            }}
          >
            <Field
              label={t("setup.storeName")}
              value={store.name}
              required
              autoFocus
              onChange={(e) => setStore({ ...store, name: e.target.value })}
            />
            <Field
              label={t("setup.storePhone")}
              value={store.phone}
              className="ltr"
              onChange={(e) => setStore({ ...store, phone: e.target.value })}
            />
            <div className="row-end">
              <Button variant="primary" type="submit" disabled={!store.name.trim()}>
                {t("common.next")}
              </Button>
            </div>
          </form>
        )}
        {step === 2 && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              start();
            }}
          >
            <Field
              label={t("setup.ownerName")}
              value={owner.name}
              required
              autoFocus
              onChange={(e) => setOwner({ ...owner, name: e.target.value })}
            />
            <Field
              label={t("setup.ownerUsername")}
              value={owner.username}
              required
              className="ltr"
              pattern="[A-Za-z0-9_.\-]{3,40}"
              onChange={(e) => setOwner({ ...owner, username: e.target.value })}
            />
            <Field
              label={t("setup.ownerPassword")}
              type="password"
              value={owner.password}
              required
              minLength={8}
              onChange={(e) => setOwner({ ...owner, password: e.target.value })}
            />
            <Field
              label={t("setup.ownerPassword2")}
              type="password"
              value={owner.password2}
              required
              minLength={8}
              onChange={(e) => setOwner({ ...owner, password2: e.target.value })}
            />
            <InlineError message={error} />
            <div className="row-end">
              <Button onClick={() => setStep(1)}>{t("common.back")}</Button>
              <Button variant="primary" type="submit" disabled={busy}>
                {t("common.next")}
              </Button>
            </div>
          </form>
        )}
        {step === 3 && phrase && (
          <div className="stack">
            <div className="recovery-warning" role="alert">
              <strong>{t("setup.phraseWarnTitle")}</strong>
              <p>{t("setup.phraseWarnBody")}</p>
            </div>
            <ol className="recovery-words ltr">
              {phrase.words.map((w, i) => (
                <li key={i}>
                  <span className="recovery-index">{i + 1}</span>
                  {w}
                </li>
              ))}
            </ol>
            <label className="check">
              <input
                type="checkbox"
                checked={written}
                onChange={(e) => setWritten(e.target.checked)}
              />
              {t("setup.phraseWritten")}
            </label>
            <div className="row-end">
              <Button variant="primary" disabled={!written} onClick={() => setStep(4)}>
                {t("common.next")}
              </Button>
            </div>
          </div>
        )}
        {step === 4 && phrase && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              finish();
            }}
          >
            <p>{t("setup.confirmBody")}</p>
            {phrase.positions.map((p, i) => (
              <Field
                key={p}
                label={`${t("setup.word")} ${p}`}
                className="ltr"
                autoFocus={i === 0}
                autoComplete="off"
                value={answers[String(p)] ?? ""}
                onChange={(e) => setAnswers({ ...answers, [String(p)]: e.target.value })}
              />
            ))}
            <InlineError message={error} />
            <div className="row-end">
              <Button onClick={() => setStep(3)}>{t("common.back")}</Button>
              <Button variant="primary" type="submit" disabled={busy}>
                {t("setup.finish")}
              </Button>
            </div>
          </form>
        )}
      </div>
    </PosterBackground>
  );
}
