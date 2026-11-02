import { useEffect, useState } from "react";
import { AppShell } from "../components/Shell";
import { DataTable, StatusBadge } from "../components/ui";
import { dateTime } from "../format";
import { get } from "../http";
import { t, type MessageKey } from "../i18n";

interface UpdateInfo {
  app_version: string;
  schema_version: number;
  history: {
    at: string;
    app_version: string;
    pending: string[];
    safety_copy: string;
    result: "migrated" | "rolled_back";
    error?: string;
  }[];
}

/** التحديث اليدوي (وثيقة التصميم 11): الإصدار، الخطوات، وسجل التحديثات بنسخ الأمان. */
export function UpdateScreen() {
  const [info, setInfo] = useState<UpdateInfo | null>(null);
  useEffect(() => {
    get<UpdateInfo>("/api/system/update/")
      .then(setInfo)
      .catch(() => setInfo(null));
  }, []);
  return (
    <AppShell title={t("update.title")}>
      <section className="card stack">
        <dl className="facts">
          <dt>{t("update.version")}</dt>
          <dd className="ltr">{info?.app_version ?? "—"}</dd>
          <dt>{t("update.schema")}</dt>
          <dd className="ltr">{info?.schema_version ?? "—"}</dd>
        </dl>
        <h2 className="card-title">{t("update.howTitle")}</h2>
        <ol className="stack">
          <li>{t("update.step1")}</li>
          <li>{t("update.step2")}</li>
          <li>{t("update.step3")}</li>
          <li>{t("update.step4")}</li>
        </ol>
      </section>
      <section className="card">
        <h2 className="card-title">{t("update.history")}</h2>
        <DataTable
          empty={t("update.none")}
          columns={[
            { key: "at", label: t("update.at") },
            { key: "version", label: t("update.version") },
            { key: "result", label: t("update.result") },
            { key: "safety", label: t("update.safety") },
          ]}
          rows={(info?.history ?? []).map((h, i) => ({
            id: String(i),
            tone: h.result === "rolled_back" ? ("danger" as const) : undefined,
            cells: {
              at: <span className="ltr">{dateTime(h.at)}</span>,
              version: <span className="ltr">{h.app_version}</span>,
              result: (
                <StatusBadge tone={h.result === "migrated" ? "success" : "danger"}>
                  {t(`update.result.${h.result}` as MessageKey)}
                </StatusBadge>
              ),
              safety: <span className="ltr hint">{h.safety_copy}</span>,
            },
          }))}
        />
      </section>
    </AppShell>
  );
}
