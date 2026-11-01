import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Health } from "../api";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { Card } from "../components/Card";
import { t } from "../i18n";
import { PrintTestCard } from "./PrintTestCard";

export const POLL_MS = 3000;

type State =
  | { kind: "checking" }
  | { kind: "online"; health: Health; restarted: boolean }
  | { kind: "offline"; error: string; status: number | null; last: Health | null };

export function HealthScreen() {
  const [state, setState] = useState<State>({ kind: "checking" });
  const [copyNote, setCopyNote] = useState<string | null>(null);
  const [report, setReport] = useState<string | null>(null);
  const firstRun = useRef<string | null>(null);
  const last = useRef<Health | null>(null);

  const check = useCallback(async () => {
    try {
      const health = await api.health();
      if (firstRun.current === null) firstRun.current = health.run_id;
      last.current = health;
      setState({ kind: "online", health, restarted: health.run_id !== firstRun.current });
    } catch (err) {
      const e = err instanceof ApiError ? err : new ApiError(String(err), null);
      setState({ kind: "offline", error: e.message, status: e.status, last: last.current });
    }
  }, []);

  useEffect(() => {
    const initial = setTimeout(check, 0);
    const timer = setInterval(check, POLL_MS);
    return () => {
      clearTimeout(initial);
      clearInterval(timer);
    };
  }, [check]);

  const copyReport = async () => {
    const text = JSON.stringify(
      {
        at: new Date().toISOString(),
        state,
        location: window.location.pathname,
        userAgent: navigator.userAgent,
      },
      null,
      2,
    );
    try {
      await navigator.clipboard.writeText(text);
      setCopyNote(t("offline.copied"));
      setReport(null);
    } catch {
      setCopyNote(t("offline.copyFailed"));
      setReport(text);
    }
  };

  if (state.kind === "checking") {
    return <p>{t("health.checking")}</p>;
  }

  if (state.kind === "offline") {
    return (
      <Alert tone="danger" title={t("offline.title")}>
        <p>{t("offline.body")}</p>
        <p className="ltr">{state.status ? `HTTP ${state.status}: ${state.error}` : state.error}</p>
        <div className="row">
          <Button variant="primary" onClick={check}>
            {t("offline.retry")}
          </Button>
          <Button onClick={copyReport}>{t("offline.copy")}</Button>
        </div>
        {copyNote && <p>{copyNote}</p>}
        {report && <pre className="ltr">{report}</pre>}
      </Alert>
    );
  }

  const { health, restarted } = state;
  const ok = health.status === "ok" && health.db_ok;
  return (
    <>
      {restarted && <Alert tone="warning" title={t("offline.restarted")} />}
      <Card title={t("health.title")}>
        <dl className="facts">
          <dt>{t("health.status")}</dt>
          <dd>
            <span className="status-dot" data-tone={ok ? "success" : "warning"} />
            {health.status === "ok" ? t("health.status.ok") : t("health.status.shutting_down")}
          </dd>
          <dt>{t("health.db")}</dt>
          <dd>
            <span className="status-dot" data-tone={health.db_ok ? "success" : "danger"} />
            {health.db_ok ? t("health.db.ok") : t("health.db.fail")}
          </dd>
          <dt>{t("health.version")}</dt>
          <dd className="ltr">{health.app_version}</dd>
          <dt>{t("health.schema")}</dt>
          <dd className="ltr">{health.schema_version}</dd>
          <dt>{t("health.run")}</dt>
          <dd className="ltr">{health.run_id}</dd>
          <dt>{t("health.dataDir")}</dt>
          <dd className="ltr">{health.data_dir}</dd>
        </dl>
      </Card>
      <PrintTestCard />
    </>
  );
}
