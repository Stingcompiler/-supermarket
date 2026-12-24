import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { EmptyState, MetricCard, MoneyValue } from "../components/ui";
import { dateTime } from "../format";
import { get } from "../http";
import { t } from "../i18n";
import { IdentityCard, usePublicIdentity } from "../identity";
import { canSell, isSupervisor, useSession } from "../session";
import type { ShiftPreview } from "../types";
import { ProductForm } from "./ProductForm";

interface Dashboard {
  as_of: string;
  products: number;
  customers: number;
  sales_today: { count: number; total: number };
  collections_today: { count: number; total: number };
  receivables: number;
  overdue: { customers: number; total: number };
  bank_pending: number;
  low_stock: number;
  last_backup: { at: string; hours_ago: number } | null;
  backup_overdue: boolean;
  shift: ShiftPreview | null;
}

export function DashboardScreen() {
  const navigate = useNavigate();
  const { user, readOnly } = useSession();
  const identity = usePublicIdentity();
  const [licensed, setLicensed] = useState(true);
  const [onbRemaining, setOnbRemaining] = useState(0);
  useEffect(() => {
    get<{ remaining: number }>("/api/setup/onboarding/")
      .then((o) => setOnbRemaining(o.remaining ?? 0))
      .catch(() => undefined);
  }, []);
  useEffect(() => {
    get<{ licensed: boolean }>("/api/license/")
      .then((l) => setLicensed(l.licensed !== false))
      .catch(() => undefined);
  }, []);
  const [d, setD] = useState<Dashboard | null>(null);
  const [adding, setAdding] = useState(false);
  const load = useCallback(() => {
    get<Dashboard>("/api/dashboard/")
      .then(setD)
      .catch(() => setD(null));
  }, []);
  useEffect(load, [load]);

  if (!d)
    return (
      <AppShell title={t("dash.title")}>
        <p>{t("common.loading")}</p>
      </AppShell>
    );
  const asOf = `${t("common.asOf")} ${dateTime(d.as_of)}`;
  return (
    <AppShell title={t("dash.title")}>
      {identity && <IdentityCard identity={identity} />}
      {onbRemaining > 0 && isSupervisor(user) && !readOnly && (
        <Alert tone="info" title={`${t("dash.onboarding")} (${onbRemaining})`}>
          <div className="row">
            <Button onClick={() => navigate("/setup/next")}>{t("dash.onboardingGo")}</Button>
          </div>
        </Alert>
      )}
      {!licensed && isSupervisor(user) && <Alert tone="warning" title={t("dash.unlicensed")} />}
      {d.backup_overdue && (
        <Alert
          tone="warning"
          title={d.last_backup ? t("dash.backupOverdue") : t("dash.backupNever")}
        >
          {!readOnly && (
            <div className="row">
              <Button onClick={() => navigate("/backup")}>{t("dash.backupNow")}</Button>
            </div>
          )}
        </Alert>
      )}
      {d.products === 0 && !readOnly && (
        <EmptyState
          title={t("dash.newStore")}
          body={t("dash.newStoreBody")}
          action={
            <Button variant="primary" onClick={() => setAdding(true)}>
              {t("dash.addProduct")}
            </Button>
          }
        />
      )}
      <div className="metrics">
        <MetricCard
          label={t("dash.salesToday")}
          value={<MoneyValue amount={d.sales_today.total} big />}
          note={t("dash.salesNote")}
        />
        <MetricCard
          label={t("dash.collections")}
          value={<MoneyValue amount={d.collections_today.total} big />}
          note={t("dash.collectionsNote")}
        />
        <MetricCard
          label={t("dash.receivables")}
          value={<MoneyValue amount={d.receivables} big />}
          note={asOf}
        />
        <MetricCard
          label={t("dash.bankPending")}
          value={<MoneyValue amount={d.bank_pending} big />}
          note={t("dash.bankPendingNote")}
          tone={d.bank_pending ? "warning" : undefined}
        />
      </div>
      <div className="grid-2">
        <section className="card">
          <h2 className="card-title">{d.shift ? t("dash.shiftOpen") : t("dash.shiftNone")}</h2>
          {d.shift ? (
            <dl className="facts">
              <dt>{t("shift.by")}</dt>
              <dd>{d.shift.opened_by}</dd>
              <dt>{t("shift.at")}</dt>
              <dd className="ltr">{dateTime(d.shift.opened_at)}</dd>
              {d.shift.expected_cash !== null && (
                <>
                  <dt>{t("dash.cashInDrawer")}</dt>
                  <dd>
                    <MoneyValue amount={d.shift.expected_cash} />
                  </dd>
                </>
              )}
            </dl>
          ) : null}
          {!readOnly && canSell(user) && (
            <div className="row">
              {d.shift ? (
                <Button variant="primary" onClick={() => navigate("/pos")}>
                  {t("dash.goPos")}
                </Button>
              ) : (
                <Button variant="primary" onClick={() => navigate("/shift")}>
                  {t("dash.openShift")}
                </Button>
              )}
            </div>
          )}
        </section>
        <section className="card">
          <dl className="facts">
            <dt>{t("dash.overdue")}</dt>
            <dd>
              <span className="ltr">{d.overdue.customers}</span> —{" "}
              <MoneyValue amount={d.overdue.total} />
            </dd>
            <dt>{t("dash.lowStock")}</dt>
            <dd className="ltr">{d.low_stock}</dd>
            <dt>{t("nav.lastBackup")}</dt>
            <dd className="ltr">
              {d.last_backup ? dateTime(d.last_backup.at) : t("nav.noBackup")}
            </dd>
          </dl>
        </section>
      </div>
      {adding && (
        <ProductForm
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            load();
          }}
        />
      )}
    </AppShell>
  );
}
