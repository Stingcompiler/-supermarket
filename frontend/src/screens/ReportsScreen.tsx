import { useCallback, useEffect, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  DataTable,
  EmptyState,
  InlineError,
  MetricCard,
  MoneyValue,
  QuantityValue,
} from "../components/ui";
import { dateTime, money } from "../format";
import { get, HttpError } from "../http";
import { t } from "../i18n";

interface ReportItem {
  code: string;
  title: string;
  group: string;
  period: boolean;
}

interface Column {
  key: string;
  label: string;
  kind: "money" | "qty" | "int" | "text" | "date" | "datetime";
}

interface Result {
  code: string;
  title: string;
  period: boolean;
  from: string | null;
  to: string | null;
  generated_at: string;
  columns: Column[];
  rows: Record<string, unknown>[];
  totals: Record<string, number>;
  notes: string[];
}

function isoDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function Cell({ kind, value }: { kind: Column["kind"]; value: unknown }) {
  if (value === null || value === undefined || value === "") return <>—</>;
  switch (kind) {
    case "money":
      return <MoneyValue amount={Number(value)} />;
    case "qty":
      return <QuantityValue milli={Number(value)} />;
    case "int":
      return <span className="ltr">{money(Number(value))}</span>;
    case "date":
      // تاريخ بلا وقت يأتي جاهزاً YYYY-MM-DD؛ لا تحويل منطقة زمنية
      return <span className="ltr nowrap">{String(value)}</span>;
    case "datetime":
      return <span className="ltr nowrap">{dateTime(String(value))}</span>;
    default:
      return <>{String(value)}</>;
  }
}

/** قالب التقارير الواحد (أمر العمل 6.6): تصفية بالفترة، جدول، إجماليات، ملاحظات، طباعة، CSV. */
export function ReportsScreen() {
  const { code } = useParams();
  const navigate = useNavigate();
  const [list, setList] = useState<{ groups: Record<string, string>; reports: ReportItem[] }>();
  const today = new Date();
  const monthAgo = new Date(today.getTime() - 29 * 86400000);
  const [from, setFrom] = useState(isoDay(monthAgo));
  const [to, setTo] = useState(isoDay(today));
  const [rawResult, setRawResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    get<{ groups: Record<string, string>; reports: ReportItem[] }>("/api/reports/")
      .then(setList)
      .catch(() => setList({ groups: {}, reports: [] }));
  }, []);

  const current = list?.reports.find((r) => r.code === code);
  const queryFor = (r: ReportItem | undefined) => (r?.period ? `?from=${from}&to=${to}` : "");
  const query = queryFor(current);
  // نتيجة تقرير آخر لا تُعرض هنا
  const result = rawResult && rawResult.code === code ? rawResult : null;

  const runFor = useCallback(
    async (r: ReportItem | undefined) => {
      if (!r) return;
      setBusy(true);
      setError(null);
      try {
        setRawResult(await get<Result>(`/api/reports/run/${r.code}/${queryFor(r)}`));
      } catch (err) {
        setRawResult(null);
        setError(err instanceof HttpError ? err.message : String(err));
      } finally {
        setBusy(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [from, to],
  );

  // ملخص: أول أربعة إجماليات مالية (الرصيد «حتى الآن»، الحركة «خلال الفترة» — القسم 11.2)
  // أكثر من أربعة: أول ثلاثة والأخير (عادة الصافي أو الإجمالي)
  const moneyTotals = result
    ? result.columns.filter((c) => c.kind === "money" && c.key in result.totals)
    : [];
  const summary =
    moneyTotals.length > 4
      ? [...moneyTotals.slice(0, 3), moneyTotals[moneyTotals.length - 1]]
      : moneyTotals;

  const groups = Object.entries(list?.groups ?? {})
    .map(([key, label]) => ({
      key,
      label,
      items: (list?.reports ?? []).filter((r) => r.group === key),
    }))
    .filter((g) => g.items.length);

  return (
    <AppShell title={result?.title ?? current?.title ?? t("reports.title")}>
      <div className="report-layout">
        <nav className="card report-list no-print" aria-label={t("reports.title")}>
          {groups.length === 0 && list && (
            <EmptyState title={t("reports.none")} body={t("reports.noneBody")} />
          )}
          {groups.map((g) => (
            <div key={g.key} className="stack">
              <div className="sidebar-section-title">{g.label}</div>
              {g.items.map((r) => (
                <button
                  key={r.code}
                  type="button"
                  className="report-link"
                  data-active={r.code === code ? "true" : undefined}
                  onClick={() => {
                    navigate(`/reports/${r.code}`);
                    void runFor(r);
                  }}
                >
                  {r.title}
                </button>
              ))}
            </div>
          ))}
        </nav>
        <section className="report-main stack">
          {!code && <p className="hint">{t("reports.pick")}</p>}
          {current && (
            <div className="card row no-print">
              {current.period ? (
                <>
                  <label className="field-label" htmlFor="rep-from">
                    {t("reports.from")}
                  </label>
                  <input
                    id="rep-from"
                    type="date"
                    className="ltr"
                    value={from}
                    onChange={(e) => setFrom(e.target.value)}
                  />
                  <label className="field-label" htmlFor="rep-to">
                    {t("reports.to")}
                  </label>
                  <input
                    id="rep-to"
                    type="date"
                    className="ltr"
                    value={to}
                    onChange={(e) => setTo(e.target.value)}
                  />
                </>
              ) : (
                <span className="hint">{t("reports.snapshot")}</span>
              )}
              <Button variant="primary" onClick={() => runFor(current)} disabled={busy}>
                {t("reports.run")}
              </Button>
              {result && (
                <>
                  <Button onClick={() => window.print()}>{t("reports.print")}</Button>
                  <a
                    className="btn"
                    data-variant="secondary"
                    href={`/api/reports/csv/${code}/${query}`}
                  >
                    {t("reports.csv")}
                  </a>
                </>
              )}
            </div>
          )}
          <InlineError message={error} />
          {result && (
            <section className="card stack report-sheet">
              <div className="print-only">
                <h2>{result.title}</h2>
              </div>
              <p className="hint">
                {result.period ? (
                  <span className="ltr">
                    {result.from} → {result.to}
                  </span>
                ) : (
                  t("reports.snapshot")
                )}{" "}
                · {t("reports.generated")}{" "}
                <span className="ltr">{dateTime(result.generated_at)}</span>
              </p>
              {summary.length > 0 && result.rows.length > 0 && (
                <div className="metrics">
                  {summary.map((c) => (
                    <MetricCard
                      key={c.key}
                      label={c.label}
                      value={<MoneyValue amount={result.totals[c.key]} big />}
                      note={result.period ? t("reports.inPeriod") : t("reports.asOfNow")}
                    />
                  ))}
                </div>
              )}
              <DataTable
                empty={t("reports.empty")}
                columns={result.columns.map((c) => ({
                  key: c.key,
                  label: c.label,
                  align: ["money", "qty", "int"].includes(c.kind) ? "end" : undefined,
                }))}
                rows={[
                  ...result.rows.map((r, i) => ({
                    id: String(i),
                    cells: Object.fromEntries(
                      result.columns.map((c) => [
                        c.key,
                        <Cell key={c.key} kind={c.kind} value={r[c.key]} />,
                      ]),
                    ),
                  })),
                  ...(Object.keys(result.totals).length && result.rows.length
                    ? [
                        {
                          id: "totals",
                          tone: "info" as const,
                          cells: Object.fromEntries(
                            result.columns.map((c, i) => [
                              c.key,
                              c.key in result.totals ? (
                                <strong key={c.key}>
                                  <Cell kind={c.kind} value={result.totals[c.key]} />
                                </strong>
                              ) : i === 0 ? (
                                <strong key={c.key}>{t("reports.total")}</strong>
                              ) : (
                                ""
                              ),
                            ]),
                          ),
                        },
                      ]
                    : []),
                ]}
              />
              {result.notes.length > 0 && (
                <details className="report-how" open>
                  <summary>{t("reports.how")}</summary>
                  <ul className="hint">
                    {result.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                </details>
              )}
            </section>
          )}
        </section>
      </div>
    </AppShell>
  );
}
