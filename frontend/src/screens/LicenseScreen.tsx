import { useEffect, useState } from "react";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { InlineError, StatusBadge, type Tone } from "../components/ui";
import { get, HttpError, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { useSession } from "../session";

export interface LicenseStatus {
  state:
    "missing" | "valid" | "support_expired" | "other_installation" | "invalid" | "not_configured";
  detail: string;
  licensed: boolean;
  sales_blocked: boolean;
  license_id: string | null;
  customer: string | null;
  store_name: string | null;
  edition: string | null;
  issued_at: string | null;
  support_until: string | null;
  installation_id: string;
}

const TONE: Record<LicenseStatus["state"], Tone> = {
  valid: "success",
  support_expired: "warning",
  other_installation: "warning",
  missing: "neutral",
  invalid: "danger",
  not_configured: "neutral",
};

/** الترخيص (وثيقة التصميم 11). الحالة للعرض فقط: البيع لا يتوقف أبداً بسبب الترخيص. */
export function LicenseScreen() {
  const { user, readOnly } = useSession();
  const [status, setStatus] = useState<LicenseStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const owner = user?.role === "owner" && !readOnly;

  useEffect(() => {
    get<LicenseStatus>("/api/license/")
      .then(setStatus)
      .catch(() => setStatus(null));
  }, []);

  const install = async (file: File | undefined) => {
    setError(null);
    if (!file) return;
    if (file.size > 16 * 1024) return setError(t("license.tooBig"));
    try {
      setStatus(await post<LicenseStatus>("/api/license/", { content: await file.text() }));
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  return (
    <AppShell title={t("license.title")}>
      <Alert tone="success" title={t("license.neverBlocks")} />
      {status && (
        <section className="card stack">
          <div className="row">
            <StatusBadge tone={TONE[status.state]}>
              {t(`license.state.${status.state}` as MessageKey)}
            </StatusBadge>
            {status.detail && <span className="hint">{status.detail}</span>}
          </div>
          <dl className="facts">
            {status.customer && (
              <>
                <dt>{t("license.customer")}</dt>
                <dd>{status.customer}</dd>
              </>
            )}
            {status.store_name && (
              <>
                <dt>{t("license.store")}</dt>
                <dd>{status.store_name}</dd>
              </>
            )}
            {status.license_id && (
              <>
                <dt>{t("license.id")}</dt>
                <dd className="ltr">{status.license_id}</dd>
              </>
            )}
            {status.support_until && (
              <>
                <dt>{t("license.supportUntil")}</dt>
                <dd className="ltr">{status.support_until}</dd>
              </>
            )}
            <dt>{t("license.installation")}</dt>
            <dd className="ltr">{status.installation_id}</dd>
          </dl>
        </section>
      )}
      {owner && (
        <section className="card stack">
          <h2 className="card-title">{t("license.install")}</h2>
          <p className="hint">{t("license.installHint")}</p>
          <input
            type="file"
            accept=".raflicense,application/json"
            aria-label={t("license.install")}
            onChange={(e) => install(e.target.files?.[0])}
          />
          <InlineError message={error} />
        </section>
      )}
      {!owner && <p className="hint">{t("license.ownerOnly")}</p>}
      <div className="row-end">
        <Button variant="text" onClick={() => window.history.back()}>
          {t("common.back")}
        </Button>
      </div>
    </AppShell>
  );
}
