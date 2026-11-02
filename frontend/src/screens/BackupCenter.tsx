import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { DataTable, Field, InlineError, StatusBadge } from "../components/ui";
import { bytes, dateTime } from "../format";
import { get, HttpError, post, put } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, isSupervisor, useSession } from "../session";
import type { BackupJob } from "../types";

interface Status {
  device_key_present: boolean;
  default_volume_id: string;
  last_success: { at: string; path: string; size_bytes: number } | null;
  jobs: BackupJob[];
}

interface Destinations {
  local: { path: string };
  volumes: { id: string; label: string; root: string; free_bytes: number }[];
  default_volume_id: string;
}

interface Policy {
  daily: number;
  weekly: number;
  monthly: number;
}

/** سياسة الاحتفاظ: تُطبَّق بعد كل نسخة ناجحة على وجهتها، ولا تحذف آخر نسخة سليمة أبداً. */
function RetentionCard({ editable }: { editable: boolean }) {
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [draft, setDraft] = useState<Record<keyof Policy, string>>({
    daily: "",
    weekly: "",
    monthly: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    get<Policy>("/api/backup/retention/")
      .then((p) => {
        setPolicy(p);
        setDraft({ daily: String(p.daily), weekly: String(p.weekly), monthly: String(p.monthly) });
      })
      .catch(() => setPolicy(null));
  }, []);

  const save = async () => {
    setError(null);
    setSaved(false);
    const body: Partial<Policy> = {};
    for (const k of ["daily", "weekly", "monthly"] as const) {
      const n = Number(draft[k]);
      if (!/^\d+$/.test(draft[k].trim()) || n > 365) return setError(t("retention.invalid"));
      body[k] = n;
    }
    try {
      setPolicy(await put<Policy>("/api/backup/retention/", body));
      setSaved(true);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  if (!policy) return null;
  return (
    <section className="card stack">
      <h2 className="card-title">{t("retention.title")}</h2>
      <p className="hint">{t("retention.hint")}</p>
      <div className="grid-4">
        {(["daily", "weekly", "monthly"] as const).map((k) => (
          <Field
            key={k}
            label={t(`retention.${k}` as MessageKey)}
            className="ltr"
            inputMode="numeric"
            disabled={!editable}
            value={draft[k]}
            onChange={(e) => setDraft({ ...draft, [k]: e.target.value })}
          />
        ))}
      </div>
      <InlineError message={error} />
      {saved && <p role="status">{t("retention.saved")}</p>}
      {editable && (
        <div className="row-end">
          <Button variant="primary" onClick={save}>
            {t("common.save")}
          </Button>
        </div>
      )}
    </section>
  );
}

export function BackupCenter() {
  const navigate = useNavigate();
  const { user, readOnly } = useSession();
  const [status, setStatus] = useState<Status | null>(null);
  const [dest, setDest] = useState<Destinations | null>(null);
  const [target, setTarget] = useState("local");
  const [phrase, setPhrase] = useState("");
  const [running, setRunning] = useState(false);
  const [outcome, setOutcome] = useState<{ ok: boolean; detail: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checkedAt, setCheckedAt] = useState(0);

  const load = useCallback(() => {
    get<Status>("/api/backup/status/")
      .then((s) => {
        setStatus(s);
        setCheckedAt(Date.now());
      })
      .catch(() => setStatus(null));
    get<Destinations>("/api/backup/destinations/")
      .then(setDest)
      .catch(() => setDest(null));
  }, []);
  useEffect(load, [load]);

  const create = async () => {
    setRunning(true);
    setOutcome(null);
    setError(null);
    try {
      const job = await post<BackupJob>(
        "/api/backup/create/",
        { destination: target, phrase: phrase || undefined },
        undefined,
        300000,
      );
      setPhrase("");
      setOutcome({ ok: true, detail: job.artifact?.path ?? "" });
    } catch (err) {
      setOutcome({ ok: false, detail: err instanceof HttpError ? err.message : String(err) });
    } finally {
      setRunning(false);
      load();
    }
  };

  const setDefault = async (volumeId: string) => {
    try {
      await put("/api/backup/destinations/", { volume_id: volumeId });
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  const overdue =
    !status?.last_success ||
    checkedAt - new Date(status.last_success.at).getTime() > 24 * 3600 * 1000;
  return (
    <AppShell title={t("backup.title")}>
      <p>
        {t("backup.protection")}:{" "}
        <StatusBadge tone={overdue ? "warning" : "success"}>
          {overdue ? t("backup.overdue") : t("backup.good")}
        </StatusBadge>
      </p>
      <div className="backup-actions">
        {!readOnly && can(user, "backup.create") && (
          <section className="card backup-card">
            <h2 className="card-title">{t("backup.create")}</h2>
            <p className="hint">{t("backup.createHint")}</p>
            <div className="stack">
              <span className="field-label">{t("backup.destination")}</span>
              <label className="radio">
                <input
                  type="radio"
                  name="dest"
                  checked={target === "local"}
                  onChange={() => setTarget("local")}
                />
                {t("backup.local")} <span className="ltr hint">{dest?.local.path}</span>
              </label>
              {dest?.volumes.map((v) => (
                <label key={v.id} className="radio">
                  <input
                    type="radio"
                    name="dest"
                    checked={target === v.id}
                    onChange={() => setTarget(v.id)}
                  />
                  {t("backup.volume")} {v.label} — {t("backup.free")}{" "}
                  <span className="ltr">{bytes(v.free_bytes)}</span>
                  <span className="hint">
                    {t("backup.volumeId")} <span className="ltr">{v.id}</span>
                  </span>
                  {dest.default_volume_id === v.id ? (
                    <StatusBadge tone="info">{t("backup.isDefault")}</StatusBadge>
                  ) : (
                    isSupervisor(user) && (
                      <Button size="sm" variant="text" onClick={() => setDefault(v.id)}>
                        {t("backup.makeDefault")}
                      </Button>
                    )
                  )}
                </label>
              ))}
              {dest?.default_volume_id &&
                !dest.volumes.some((v) => v.id === dest.default_volume_id) && (
                  <Alert tone="warning" title={t("backup.defaultMissing")}>
                    <p>
                      {t("backup.volumeId")} <span className="ltr">{dest.default_volume_id}</span> —{" "}
                      {t("backup.defaultMissingHint")}
                    </p>
                  </Alert>
                )}
              {status && !status.device_key_present && (
                <>
                  <p className="hint">{t("backup.needPhrase")}</p>
                  <Field
                    label={t("phrase.label")}
                    className="ltr"
                    autoComplete="off"
                    value={phrase}
                    onChange={(e) => setPhrase(e.target.value)}
                  />
                </>
              )}
              {running && (
                <div className="progress" role="status">
                  <div className="progress-bar" />
                  <span>
                    {t("backup.running")} {t("backup.stage")}
                  </span>
                </div>
              )}
              {outcome?.ok && (
                <Alert tone="success" title={t("backup.ok")}>
                  <p className="ltr">{outcome.detail}</p>
                </Alert>
              )}
              {outcome && !outcome.ok && (
                <Alert tone="danger" title={t("backup.failed")}>
                  <p>{outcome.detail}</p>
                  <p>{t("backup.prevSafe")}</p>
                </Alert>
              )}
              <InlineError message={error} />
              <Button variant="primary" size="lg" onClick={create} disabled={running}>
                {t("backup.create")}
              </Button>
            </div>
          </section>
        )}
        {isSupervisor(user) && !readOnly && (
          <section className="card backup-card">
            <h2 className="card-title">{t("backup.openReader")}</h2>
            <p className="hint">{t("backup.openReaderHint")}</p>
            <Button onClick={() => navigate("/reader/open")}>{t("backup.openReader")}</Button>
          </section>
        )}
        {user?.role === "owner" && !readOnly && (
          <section className="card backup-card" data-tone="danger">
            <h2 className="card-title">{t("backup.restore")}</h2>
            <p className="hint">{t("backup.restoreHint")}</p>
            <Button variant="danger" onClick={() => navigate("/restore")}>
              {t("backup.restore")}
            </Button>
          </section>
        )}
      </div>
      <RetentionCard editable={!readOnly && isSupervisor(user)} />
      <section className="card">
        <h2 className="card-title">{t("backup.history")}</h2>
        <DataTable
          empty={t("nav.noBackup")}
          columns={[
            { key: "when", label: t("backup.when") },
            { key: "trigger", label: t("backup.status") },
            { key: "by", label: t("backup.by") },
            { key: "where", label: t("backup.where") },
            { key: "size", label: t("backup.size"), align: "end" },
          ]}
          rows={(status?.jobs ?? []).map((j) => ({
            id: j.id,
            tone: j.status === "failed" ? "danger" : undefined,
            cells: {
              when: <span className="ltr">{dateTime(j.started_at)}</span>,
              trigger: (
                <>
                  <StatusBadge
                    tone={
                      j.status === "succeeded"
                        ? "success"
                        : j.status === "failed"
                          ? "danger"
                          : "neutral"
                    }
                  >
                    {t(`backup.status.${j.status}` as MessageKey)}
                  </StatusBadge>{" "}
                  {t(`backup.trigger.${j.trigger}` as MessageKey)}
                  {j.error && <span className="hint"> — {j.error}</span>}
                </>
              ),
              by: j.started_by,
              where: (
                <>
                  <span className="ltr">{j.artifact?.path ?? j.destination}</span>
                  {j.artifact?.deleted_at && (
                    <>
                      {" "}
                      <StatusBadge tone="neutral">{t("retention.removed")}</StatusBadge>
                    </>
                  )}
                </>
              ),
              size: j.artifact ? <span className="ltr">{bytes(j.artifact.size_bytes)}</span> : "—",
            },
          }))}
        />
      </section>
    </AppShell>
  );
}
