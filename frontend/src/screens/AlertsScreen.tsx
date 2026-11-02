import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Alert } from "../components/Alert";
import { useAlerts, type AlertItem } from "../alerts";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  EmptyState,
  Field,
  FilterPills,
  InlineError,
  StatusBadge,
  type Tone,
} from "../components/ui";
import { dateTime, money, qty } from "../format";
import { get, HttpError, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { isSupervisor, useSession } from "../session";

type Filter = "active" | "resolved" | "all";

export const LEVEL_TONE: Record<AlertItem["level"], Tone> = {
  blocking: "danger",
  approval: "warning",
  follow_up: "info",
  info: "neutral",
};

const n = (v: unknown) => (typeof v === "number" ? v : 0);
const s = (v: unknown) => (typeof v === "string" ? v : "");

/** سطر التفاصيل بحسب القاعدة؛ القيم من الخادم ولا يُعاد حسابها. */
export function describe(a: AlertItem): string {
  const d = a.detail;
  switch (a.rule) {
    case "low_stock":
      return `${t("alerts.d.stock")} ${qty(n(d.qty_milli))} ${s(d.unit)} · ${t("alerts.d.reorder")} ${qty(n(d.reorder_level_milli))}`;
    case "debt_due":
      return `${t("alerts.d.overdue")} ${money(n(d.overdue))}`;
    case "backup_late":
      return d.last_backup_at
        ? `${t("alerts.d.lastBackup")} ${dateTime(s(d.last_backup_at))}`
        : t("nav.noBackup");
    case "backup_failed":
      return s(d.error);
    case "backup_done":
      return s(d.destination);
    case "shift_variance":
      return `${t("alerts.d.difference")} ${money(n(d.difference))} — ${s(d.reason)}`;
    case "credit_over_limit":
      return `${s(d.number)} · ${t("alerts.d.debtAfter")} ${money(n(d.debt_after))} / ${money(n(d.credit_limit))} · ${t("alerts.d.approvedBy")} ${s(d.approved_by)}`;
    case "disk_low":
      return `${t("alerts.d.freeMb")} ${n(d.free_mb)} MB`;
    case "reader_data_age":
      return d.data_as_of ? `${t("reader.asOf")} ${dateTime(s(d.data_as_of))}` : "";
    default:
      return "";
  }
}

export function linkFor(a: AlertItem): string | null {
  const d = a.detail;
  switch (a.rule) {
    case "low_stock":
      return `/products/${s(d.product_id)}`;
    case "debt_due":
      return `/customers/${s(d.customer_id)}`;
    case "shift_variance":
      return "/shift";
    case "credit_over_limit":
      return `/sales/${s(d.sale_id)}`;
    case "backup_late":
    case "backup_failed":
    case "backup_done":
      return "/backup";
    default:
      return null;
  }
}

export function AlertsScreen() {
  const { user, readOnly } = useSession();
  const { refresh } = useAlerts();
  const [filter, setFilter] = useState<Filter>("active");
  const [items, setItems] = useState<AlertItem[] | null>(null);
  const [fromBackup, setFromBackup] = useState(false);
  const [approving, setApproving] = useState<AlertItem | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    get<{ reader: boolean; items: AlertItem[] }>(`/api/alerts/?status=${filter}`)
      .then((r) => {
        setItems(r.items);
        setFromBackup(r.reader);
      })
      .catch(() => setItems([]));
  }, [filter]);
  useEffect(load, [load]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      load();
      await refresh();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  const supervisor = isSupervisor(user);
  return (
    <AppShell
      title={t("alerts.title")}
      actions={
        !readOnly && (
          <>
            {supervisor && (
              <Button onClick={() => act(() => post("/api/alerts/run/"))}>
                {t("alerts.checkNow")}
              </Button>
            )}
            <Button onClick={() => act(() => post("/api/alerts/read-all/"))}>
              {t("alerts.readAll")}
            </Button>
          </>
        )
      }
    >
      {fromBackup && <Alert tone="warning" title={t("alerts.fromBackup")} />}
      {!fromBackup && (
        <FilterPills
          value={filter}
          onChange={setFilter}
          options={[
            { value: "active", label: t("alerts.f.active") },
            { value: "resolved", label: t("alerts.f.resolved") },
            { value: "all", label: t("alerts.f.all") },
          ]}
        />
      )}
      <InlineError message={error} />
      {approving && (
        <section className="card stack">
          <h2 className="card-title">
            {t("alerts.approve")} — {approving.rule_name}: {approving.title}
          </h2>
          <p>{describe(approving)}</p>
          <Field label={t("alerts.note")} value={note} onChange={(e) => setNote(e.target.value)} />
          <div className="row-end">
            <Button variant="text" onClick={() => setApproving(null)}>
              {t("common.cancel")}
            </Button>
            <Button
              variant="primary"
              onClick={() =>
                act(async () => {
                  await post(`/api/alerts/${approving.id}/approve/`, { note });
                  setApproving(null);
                  setNote("");
                })
              }
            >
              {t("alerts.approve")}
            </Button>
          </div>
        </section>
      )}
      {items === null ? (
        <p>{t("common.loading")}</p>
      ) : items.length === 0 ? (
        <EmptyState title={t("alerts.empty")} body={t("alerts.emptyBody")} />
      ) : (
        <ul className="alert-list">
          {items.map((a) => {
            const to = linkFor(a);
            return (
              <li key={a.id} className="alert-item card" data-read={a.read ? "true" : undefined}>
                <div className="row">
                  <StatusBadge tone={LEVEL_TONE[a.level]}>
                    {t(`alerts.level.${a.level}` as MessageKey)}
                  </StatusBadge>
                  <strong>{a.rule_name}</strong>
                  {a.title && a.title !== a.rule_name && <span>— {a.title}</span>}
                  {!a.active && (
                    <StatusBadge tone="success">
                      {t(`alerts.res.${a.resolution || "auto"}` as MessageKey)}
                    </StatusBadge>
                  )}
                </div>
                <p className="alert-detail">{describe(a)}</p>
                <div className="row hint">
                  {a.first_seen && <span className="ltr">{dateTime(a.first_seen)}</span>}
                  {!!a.seen_count && a.seen_count > 1 && (
                    <span>
                      · {t("alerts.seen")} <span className="ltr">{a.seen_count}</span>
                    </span>
                  )}
                  {a.resolved_by && (
                    <span>
                      · {a.resolved_by}
                      {a.resolution_note ? ` — ${a.resolution_note}` : ""}
                    </span>
                  )}
                </div>
                <div className="row-end">
                  {to && <Link to={to}>{t("alerts.open")}</Link>}
                  {!readOnly && !a.from_backup && !a.read && a.active && (
                    <Button
                      size="sm"
                      variant="text"
                      onClick={() => act(() => post(`/api/alerts/${a.id}/read/`))}
                    >
                      {t("alerts.markRead")}
                    </Button>
                  )}
                  {!readOnly && supervisor && a.active && a.level === "approval" && (
                    <Button size="sm" onClick={() => setApproving(a)}>
                      {t("alerts.approve")}
                    </Button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </AppShell>
  );
}
