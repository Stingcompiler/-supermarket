import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { AppShell } from "../components/Shell";
import {
  DataTable,
  Field,
  FilterPills,
  MetricCard,
  MoneyValue,
  StatusBadge,
} from "../components/ui";
import { dateOnly, dateTime } from "../format";
import { get } from "../http";
import { t, type MessageKey } from "../i18n";

type Tab = "aging" | "collections" | "credits" | "writeOffs" | "overLimit";
const BUCKETS = ["not_due", "d1_30", "d31_60", "d61_90", "d90_plus"] as const;
const BUCKET_LABEL: Record<(typeof BUCKETS)[number], MessageKey> = {
  not_due: "rpt.notDue",
  d1_30: "rpt.d1_30",
  d31_60: "rpt.d31_60",
  d61_90: "rpt.d61_90",
  d90_plus: "rpt.d90_plus",
};

interface AgingRow {
  customer_id: string;
  name: string;
  total: number;
  [k: string]: number | string;
}

export function DebtReportsScreen() {
  const navigate = useNavigate();
  const today = new Date().toISOString().slice(0, 10);
  const [tab, setTab] = useState<Tab>("aging");
  const [range, setRange] = useState({ from: today, to: today });
  const [aging, setAging] = useState<{
    as_of: string;
    rows: AgingRow[];
    totals: Record<string, number>;
  } | null>(null);
  const [col, setCol] = useState<{
    rows: { kind: string; method: string; staff: string; total: number; count: number }[];
    summary: Record<string, number>;
  } | null>(null);
  const [credits, setCredits] = useState<{
    as_of: string;
    rows: { customer_id: string; name: string; total: number }[];
    total: number;
  } | null>(null);
  const [writeOffs, setWriteOffs] = useState<
    {
      number: string;
      customer: string;
      amount: number;
      reason: string;
      status: string;
      by: string;
      at: string;
    }[]
  >([]);
  const [overLimit, setOverLimit] = useState<
    {
      number: string;
      at: string;
      cashier: string;
      approved_by: string;
      debt_after: number;
      credit_limit: number;
    }[]
  >([]);

  useEffect(() => {
    if (tab === "aging")
      get<typeof aging>("/api/reports/aging/")
        .then(setAging)
        .catch(() => setAging(null));
    if (tab === "credits")
      get<typeof credits>("/api/reports/credit-balances/")
        .then(setCredits)
        .catch(() => setCredits(null));
    if (tab === "writeOffs")
      get<typeof writeOffs>("/api/reports/write-offs/")
        .then(setWriteOffs)
        .catch(() => setWriteOffs([]));
    if (tab === "overLimit")
      get<typeof overLimit>("/api/reports/over-limit/")
        .then(setOverLimit)
        .catch(() => setOverLimit([]));
  }, [tab]);
  useEffect(() => {
    if (tab === "collections")
      get<typeof col>(`/api/reports/collections/?from=${range.from}&to=${range.to}`)
        .then(setCol)
        .catch(() => setCol(null));
  }, [tab, range]);

  return (
    <AppShell title={t("rpt.title")}>
      <FilterPills<Tab>
        value={tab}
        onChange={setTab}
        options={[
          { value: "aging", label: t("rpt.aging") },
          { value: "collections", label: t("rpt.collections") },
          { value: "credits", label: t("rpt.credits") },
          { value: "writeOffs", label: t("rpt.writeOffs") },
          { value: "overLimit", label: t("rpt.overLimit") },
        ]}
      />
      {tab === "aging" && aging && (
        <section className="card stack">
          <p className="hint">
            {t("rpt.asOf")} <span className="ltr">{dateOnly(aging.as_of)}</span> — {t("rpt.howTo")}
          </p>
          <div className="metrics">
            {BUCKETS.map((b) => (
              <MetricCard
                key={b}
                label={t(BUCKET_LABEL[b])}
                value={<MoneyValue amount={aging.totals[b] ?? 0} big />}
                note={t("rpt.asOf")}
                tone={b === "d90_plus" && aging.totals[b] ? "warning" : undefined}
              />
            ))}
          </div>
          <DataTable
            empty="—"
            columns={[
              { key: "name", label: t("cust.name") },
              ...BUCKETS.map((b) => ({ key: b, label: t(BUCKET_LABEL[b]), align: "end" as const })),
              { key: "total", label: t("rpt.total"), align: "end" },
            ]}
            rows={aging.rows.map((r) => ({
              id: r.customer_id,
              onClick: () => navigate(`/customers/${r.customer_id}`),
              cells: Object.fromEntries([
                ["name", r.name],
                ...BUCKETS.map((b) => [b, <MoneyValue key={b} amount={Number(r[b])} />]),
                ["total", <MoneyValue key="t" amount={r.total} />],
              ]),
            }))}
          />
        </section>
      )}
      {tab === "collections" && (
        <section className="card stack">
          <div className="row">
            <Field
              label={t("rpt.from")}
              type="date"
              className="ltr"
              value={range.from}
              onChange={(e) => setRange({ ...range, from: e.target.value })}
            />
            <Field
              label={t("rpt.to")}
              type="date"
              className="ltr"
              value={range.to}
              onChange={(e) => setRange({ ...range, to: e.target.value })}
            />
          </div>
          <p className="hint">{t("rpt.collectionsHow")}</p>
          {col && (
            <>
              <div className="metrics">
                <MetricCard
                  label={t("rpt.sumCollections")}
                  value={<MoneyValue amount={col.summary.collections} big />}
                  note={t("dash.collectionsNote")}
                />
                <MetricCard
                  label={t("rpt.sumWithSale")}
                  value={<MoneyValue amount={col.summary.with_sale} big />}
                  note={t("dash.salesNote")}
                />
                <MetricCard
                  label={t("rpt.sumCreditApplied")}
                  value={<MoneyValue amount={col.summary.credit_applied} big />}
                  note={t("rpt.collections")}
                />
                <MetricCard
                  label={t("rpt.sumWriteOffs")}
                  value={<MoneyValue amount={col.summary.write_offs} big />}
                  note={t("rpt.writeOffs")}
                  tone={col.summary.write_offs ? "warning" : undefined}
                />
                <MetricCard
                  label={t("rpt.sumCreditNotes")}
                  value={<MoneyValue amount={col.summary.credit_notes} big />}
                  note={t("ret.title")}
                />
              </div>
              <DataTable
                empty="—"
                columns={[
                  { key: "kind", label: t("rpt.kind") },
                  { key: "method", label: t("rpt.method") },
                  { key: "staff", label: t("rpt.staff") },
                  { key: "count", label: t("rpt.count"), align: "end" },
                  { key: "total", label: t("rpt.total"), align: "end" },
                ]}
                rows={col.rows.map((r, i) => ({
                  id: String(i),
                  cells: {
                    kind: t(`kind.${r.kind}` as MessageKey),
                    method: t(`method.${r.method}` as MessageKey),
                    staff: r.staff,
                    count: <span className="ltr">{r.count}</span>,
                    total: <MoneyValue amount={r.total} />,
                  },
                }))}
              />
            </>
          )}
        </section>
      )}
      {tab === "credits" && credits && (
        <section className="card stack">
          <MetricCard
            label={t("rpt.credits")}
            value={<MoneyValue amount={credits.total} big />}
            note={`${t("rpt.asOf")} ${dateTime(credits.as_of)}`}
          />
          <DataTable
            empty="—"
            columns={[
              { key: "name", label: t("cust.name") },
              { key: "total", label: t("stmt.credit"), align: "end" },
            ]}
            rows={credits.rows.map((r) => ({
              id: r.customer_id,
              onClick: () => navigate(`/customers/${r.customer_id}`),
              cells: { name: r.name, total: <MoneyValue amount={r.total} /> },
            }))}
          />
        </section>
      )}
      {tab === "writeOffs" && (
        <section className="card">
          <DataTable
            empty="—"
            columns={[
              { key: "number", label: t("stmt.doc") },
              { key: "at", label: t("stmt.date") },
              { key: "customer", label: t("cust.name") },
              { key: "reason", label: t("stmt.waiveReason") },
              { key: "by", label: t("backup.by") },
              { key: "amount", label: t("stmt.amount"), align: "end" },
            ]}
            rows={writeOffs.map((r) => ({
              id: r.number,
              cells: {
                number: (
                  <>
                    {<span className="ltr">{r.number}</span>}{" "}
                    {r.status === "reversed" && (
                      <StatusBadge tone="neutral">{t("stmt.reversed")}</StatusBadge>
                    )}
                  </>
                ),
                at: <span className="ltr">{dateTime(r.at)}</span>,
                customer: r.customer,
                reason: r.reason,
                by: r.by,
                amount: <MoneyValue amount={r.amount} />,
              },
            }))}
          />
        </section>
      )}
      {tab === "overLimit" && (
        <section className="card">
          <DataTable
            empty="—"
            columns={[
              { key: "number", label: t("sales.number") },
              { key: "at", label: t("stmt.date") },
              { key: "cashier", label: t("sales.cashier") },
              { key: "by", label: t("rpt.approvedBy") },
              { key: "after", label: t("rpt.debtAfter"), align: "end" },
              { key: "limit", label: t("rpt.limit"), align: "end" },
            ]}
            rows={overLimit.map((r) => ({
              id: r.number,
              cells: {
                number: <span className="ltr">{r.number}</span>,
                at: <span className="ltr">{dateTime(r.at)}</span>,
                cashier: r.cashier,
                by: r.approved_by,
                after: <MoneyValue amount={r.debt_after} />,
                limit: <MoneyValue amount={r.credit_limit} />,
              },
            }))}
          />
        </section>
      )}
    </AppShell>
  );
}
