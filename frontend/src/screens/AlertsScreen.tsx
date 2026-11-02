import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Alert } from "../components/Alert";
import { useAlerts, type AlertItem } from "../alerts";
import { describe, LEVEL_TONE, linkFor } from "../alertText";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { EmptyState, Field, FilterPills, InlineError, StatusBadge } from "../components/ui";
import { dateTime } from "../format";
import { get, HttpError, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { isSupervisor, useSession } from "../session";

type Filter = "active" | "resolved" | "all";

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
