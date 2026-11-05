import { useCallback, useEffect, useState } from "react";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { DataTable, Field } from "../components/ui";
import { dateTime } from "../format";
import { get } from "../http";
import { actionLabel, detailPairs } from "../auditText";
import { t } from "../i18n";

interface Event {
  sequence: number;
  at: string;
  actor: string;
  action: string;
  target_type: string;
  payload: Record<string, unknown>;
  cost_hidden?: boolean;
}

export function AuditScreen() {
  const [rows, setRows] = useState<Event[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [filters, setFilters] = useState({ action: "", from: "", to: "" });

  const query = useCallback(
    (before?: number) => {
      const params = new URLSearchParams();
      if (filters.action) params.set("action", filters.action);
      if (filters.from) params.set("from", filters.from);
      if (filters.to) params.set("to", filters.to);
      if (before) params.set("before", String(before));
      return get<{ results: Event[]; next_before: number | null }>(
        `/api/audit/?${params.toString()}`,
      );
    },
    [filters],
  );

  useEffect(() => {
    query()
      .then((r) => {
        setRows(r.results);
        setNext(r.next_before);
      })
      .catch(() => setRows([]));
  }, [query]);

  return (
    <AppShell title={t("audit.title")}>
      <div className="row">
        <Field
          label={t("audit.filterAction")}
          className="ltr"
          value={filters.action}
          onChange={(e) => setFilters({ ...filters, action: e.target.value })}
        />
        <Field
          label={t("audit.from")}
          type="date"
          className="ltr"
          value={filters.from}
          onChange={(e) => setFilters({ ...filters, from: e.target.value })}
        />
        <Field
          label={t("audit.to")}
          type="date"
          className="ltr"
          value={filters.to}
          onChange={(e) => setFilters({ ...filters, to: e.target.value })}
        />
      </div>
      <section className="card">
        <DataTable
          empty="—"
          columns={[
            { key: "seq", label: "#" },
            { key: "at", label: t("stmt.date") },
            { key: "actor", label: t("audit.actor") },
            { key: "action", label: t("audit.action") },
            { key: "details", label: t("audit.details") },
          ]}
          rows={rows.map((r) => ({
            id: String(r.sequence),
            cells: {
              seq: <span className="ltr">{r.sequence}</span>,
              at: <span className="ltr nowrap">{dateTime(r.at)}</span>,
              actor: r.actor,
              action: <span title={r.action}>{actionLabel(r.action)}</span>,
              details: (
                <div className="audit-details">
                  <span className="audit-pairs">
                    {detailPairs(r.payload).map(([label, value]) => (
                      <span key={label} className="audit-pair">
                        <span className="hint">{label}:</span> <bdi>{value}</bdi>
                      </span>
                    ))}
                  </span>
                  {r.cost_hidden && <span className="hint">{t("audit.costHidden")}</span>}
                  <details className="audit-raw">
                    <summary>{t("audit.raw")}</summary>
                    <code className="ltr payload">{JSON.stringify(r.payload, null, 1)}</code>
                  </details>
                </div>
              ),
            },
          }))}
        />
        {next && (
          <div className="row-end">
            <Button
              onClick={async () => {
                const r = await query(next);
                setRows([...rows, ...r.results]);
                setNext(r.next_before);
              }}
            >
              {t("audit.more")}
            </Button>
          </div>
        )}
      </section>
    </AppShell>
  );
}
