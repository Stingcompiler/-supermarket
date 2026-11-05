import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  DataTable,
  Field,
  InlineError,
  MoneyValue,
  QuantityValue,
  StatusBadge,
} from "../components/ui";
import { dateTime, money, parseAmount, parseQtyMilli, qty } from "../format";
import { get, HttpError, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, useSession } from "../session";
import type { Sale } from "../types";

export function SalesScreen() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Sale[]>([]);
  useEffect(() => {
    get<Sale[]>(`/api/sales/search/?q=${encodeURIComponent(q)}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [q]);
  return (
    <AppShell title={t("sales.title")}>
      <input
        className="search"
        aria-label={t("sales.search")}
        placeholder={t("sales.search")}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <section className="card">
        <DataTable
          empty={t("sales.empty")}
          columns={[
            { key: "number", label: t("sales.number") },
            { key: "at", label: t("stmt.date") },
            { key: "customer", label: t("sales.customer") },
            { key: "cashier", label: t("sales.cashier") },
            { key: "status", label: t("sales.docStatus") },
            { key: "total", label: t("pos.total"), align: "end" },
          ]}
          rows={rows.map((s) => ({
            id: s.id,
            onClick: () => navigate(`/sales/${s.id}`),
            cells: {
              number: <span className="ltr">{s.number}</span>,
              at: <span className="ltr">{dateTime(s.posted_at)}</span>,
              customer: s.customer?.name ?? "—",
              cashier: s.posted_by,
              status: (
                <StatusBadge tone={s.status === "posted" ? "success" : "neutral"}>
                  {t(`sales.status.${s.status}` as MessageKey)}
                </StatusBadge>
              ),
              total: <MoneyValue amount={s.total} />,
            },
          }))}
        />
      </section>
    </AppShell>
  );
}

interface ReturnInfo {
  sale: Sale;
  lines: {
    id: string;
    product: string;
    unit: string;
    is_weighed: boolean;
    qty_milli: number;
    returned_milli: number;
    returnable_milli: number;
    unit_price: number;
    total: number;
    net_total?: number;
    refunded?: number;
    base_unit?: string;
    unit_factor_milli?: number;
    base_qty_milli?: number;
    returnable_base_milli?: number;
  }[];
  unpaid: number;
  refundable: number;
  pending_bank: number;
  has_customer: boolean;
  returns: {
    id: string;
    number: string;
    total: number;
    reduce_debt: number;
    cash_refund: number;
    customer_credit: number;
    reason: string;
    posted_at: string;
    posted_by: string;
  }[];
}

type ReturnLineInfo = ReturnInfo["lines"][number];

/** بند بيع بوحدة غير الأساسية (كرتونة): يُدخل المرتجع بالوحدة الأساسية (عبوات) ليمكن رد بعضها. */
function byPack(l: ReturnLineInfo) {
  return (l.unit_factor_milli ?? 1000) !== 1000;
}

/** الكمية والمتبقي بالوحدة الأساسية (للكرتونة) أو بوحدة البيع. */
function entryView(l: ReturnLineInfo) {
  return byPack(l)
    ? { returnable: l.returnable_base_milli ?? 0, unit: l.base_unit ?? l.unit }
    : { returnable: l.returnable_milli, unit: l.unit };
}

/** تقدير محلي بصيغة الخادم نفسها (تراكمي من حصة البند بعد خصم الفاتورة) ريثما يصل جواب quote. */
function localEstimate(info: ReturnInfo, qtys: Record<string, string>) {
  return info.lines.reduce((sum, l) => {
    const m = parseQtyMilli(qtys[l.id] ?? "");
    if (!m) return sum;
    const factor = l.unit_factor_milli ?? 1000;
    const totalBase = l.base_qty_milli ?? l.qty_milli;
    const returnedBase = totalBase - (l.returnable_base_milli ?? l.returnable_milli);
    const mBase = byPack(l) ? m : Math.floor((m * factor) / 1000);
    const net = l.net_total ?? l.total;
    const done = returnedBase + mBase;
    const cumulative = Math.floor((net * done * 2 + totalBase) / (2 * totalBase)); // نصف لأعلى
    return sum + cumulative - (l.refunded ?? 0);
  }, 0);
}

function returnLines(info: ReturnInfo, qtys: Record<string, string>) {
  return info.lines.flatMap((l) => {
    const m = parseQtyMilli(qtys[l.id] ?? "") ?? 0;
    if (m <= 0) return [];
    return [
      byPack(l) ? { sale_line_id: l.id, base_qty_milli: m } : { sale_line_id: l.id, qty_milli: m },
    ];
  });
}

export function SaleDetailScreen() {
  const { id } = useParams();
  const { user, readOnly } = useSession();
  const [info, setInfo] = useState<ReturnInfo | null>(null);
  const [qtys, setQtys] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [split, setSplit] = useState({ reduce: "", cash: "", credit: "" });
  const [done, setDone] = useState<{ id: string; number: string } | null>(null);
  const [printNote, setPrintNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [quoteState, setQuoteState] = useState<{ key: string; total: number } | null>(null);
  const [quoteError, setQuoteError] = useState<{ key: string; message: string } | null>(null);
  const key = useRef<string | null>(null);

  const load = useCallback(() => {
    get<ReturnInfo>(`/api/sales/${id}/return-info/`)
      .then(setInfo)
      .catch(() => setInfo(null));
  }, [id]);
  useEffect(load, [load]);

  // كلما تغيّرت الكميات أو المرتجعات السابقة يُسأل الخادم عن قيمة المرتجع؛ المفتاح يجمعهما فلا
  // يُعرض جواب قديم لكميات أُعيد إدخالها بعد مرتجع (3-S4)
  const qtysKey = JSON.stringify(qtys);
  const quoteKey = `${qtysKey}|${info?.returns.length ?? 0}`;
  useEffect(() => {
    if (!info) return;
    const lines = returnLines(info, JSON.parse(qtysKey) as Record<string, string>);
    if (lines.length === 0) return;
    let alive = true;
    post<{ total: number }>(`/api/sales/${id}/return-quote/`, { lines })
      .then((q) => {
        if (alive && typeof q.total === "number") setQuoteState({ key: quoteKey, total: q.total });
      })
      .catch((err) => {
        if (alive)
          setQuoteError({
            key: quoteKey,
            message: err instanceof HttpError ? err.message : String(err),
          });
      });
    return () => {
      alive = false;
    };
  }, [id, info, qtysKey, quoteKey]);
  // جواب الخادم للكميات الحالية هو المعتمد؛ وإلا تقدير محلي بالصيغة نفسها حتى يصل
  const quote =
    quoteState && quoteState.key === quoteKey
      ? quoteState.total
      : info
        ? localEstimate(info, qtys)
        : 0;
  // خطأ quote يخص الكميات التي سببته وحدها، ويزول متى تغيّرت أو نجح quote لها
  const quoteMessage =
    quoteError && quoteError.key === quoteKey && quoteState?.key !== quoteKey
      ? quoteError.message
      : null;

  if (!info)
    return (
      <AppShell title={t("sales.title")}>
        <p>{t("common.loading")}</p>
      </AppShell>
    );

  // قيمة المرتجع من الخادم (quote): تراكمية وبعد خصم الفاتورة؛ الواجهة لا تحسبها بنفسها
  const value = quote;
  const reduce = parseAmount(split.reduce || "0") ?? 0;
  const cash = parseAmount(split.cash || "0") ?? 0;
  const credit = parseAmount(split.credit || "0") ?? 0;

  const suggest = () => {
    const r = Math.min(value, info.unpaid);
    const rest = value - r;
    setSplit({
      reduce: r ? String(r) : "",
      cash: !info.has_customer && rest ? String(rest) : "",
      credit: info.has_customer && rest ? String(rest) : "",
    });
  };

  const submit = async () => {
    setError(null);
    if (!reason.trim()) return setError(t("ret.reason"));
    if (reduce + cash + credit !== value) return setError(t("ret.mustEqual"));
    if (cash + credit > info.refundable) return setError(t("ret.noCashUnpaid"));
    const lines = returnLines(info, qtys);
    if (!key.current) key.current = crypto.randomUUID();
    setBusy(true);
    try {
      const r = await post<{ id: string; result: { number: string } }>(
        `/api/sales/${id}/returns/`,
        { lines, reason, reduce_debt: reduce, cash_refund: cash, customer_credit: credit },
        key.current,
      );
      key.current = null;
      setDone({ id: r.id, number: r.result.number });
      setQtys({});
      setReason("");
      setSplit({ reduce: "", cash: "", credit: "" });
      load();
    } catch (err) {
      if (err instanceof HttpError && err.status !== null) key.current = null;
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const s = info.sale;
  const canReturn = !readOnly && can(user, "sale.return") && s.status === "posted";
  return (
    <AppShell title={`${t("sales.number")} ${s.number}`}>
      <section className="card">
        <dl className="facts">
          <dt>{t("stmt.date")}</dt>
          <dd className="ltr">{dateTime(s.posted_at)}</dd>
          <dt>{t("sales.customer")}</dt>
          <dd>{s.customer?.name ?? "—"}</dd>
          <dt>{t("sales.cashier")}</dt>
          <dd>{s.posted_by}</dd>
          <dt>{t("pos.total")}</dt>
          <dd>
            <MoneyValue amount={s.total} big />
          </dd>
          <dt>{t("ret.unpaid")}</dt>
          <dd>
            <MoneyValue amount={info.unpaid} />
          </dd>
          <dt>{t("ret.refundable")}</dt>
          <dd>
            <MoneyValue amount={info.refundable} />
          </dd>
        </dl>
        {info.pending_bank > 0 && <Alert tone="warning" title={t("ret.pendingNote")} />}
      </section>
      {done && (
        <Alert tone="success" title={`${t("ret.done")} ${done.number}`}>
          <div className="row">
            <Button
              onClick={async () => {
                try {
                  await post(`/api/sales-returns/${done.id}/print/`, {});
                  setPrintNote(t("pay.printed"));
                } catch (err) {
                  setPrintNote(err instanceof HttpError ? err.message : String(err));
                }
              }}
            >
              {t("ret.print")}
            </Button>
            {printNote && <span>{printNote}</span>}
          </div>
        </Alert>
      )}
      <section className="card stack">
        <h2 className="card-title">{t("ret.title")}</h2>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t("pur.product")}</th>
                <th data-align="end">{t("pur.qty")}</th>
                <th data-align="end">{t("ret.returned")}</th>
                <th data-align="end">{t("ret.returnable")}</th>
                <th data-align="end">{t("product.price")}</th>
                {canReturn && <th>{t("ret.qty")}</th>}
              </tr>
            </thead>
            <tbody>
              {info.lines.map((l) => {
                const v = entryView(l);
                const totalEntry = byPack(l) ? (l.base_qty_milli ?? 0) : l.qty_milli;
                return (
                  <tr key={l.id}>
                    <td>{l.product}</td>
                    <td data-align="end">
                      <QuantityValue milli={l.qty_milli} unit={l.unit} />
                    </td>
                    <td data-align="end">
                      <QuantityValue milli={totalEntry - v.returnable} unit={v.unit} />
                    </td>
                    <td data-align="end">
                      <QuantityValue milli={v.returnable} unit={v.unit} />
                    </td>
                    <td data-align="end">
                      <MoneyValue amount={l.unit_price} />
                    </td>
                    {canReturn && (
                      <td>
                        <input
                          className="cell-input ltr"
                          aria-label={`${t("ret.qty")} ${l.product}`}
                          title={byPack(l) ? `${t("ret.inUnit")} ${v.unit}` : undefined}
                          disabled={v.returnable <= 0}
                          placeholder={qty(v.returnable)}
                          value={qtys[l.id] ?? ""}
                          onChange={(e) => setQtys({ ...qtys, [l.id]: e.target.value })}
                        />
                        {byPack(l) && <span className="hint"> {v.unit}</span>}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {canReturn && value > 0 && (
          <div className="stack">
            <p>
              {t("ret.value")}: <MoneyValue amount={value} big /> —{" "}
              <span className="hint">{t("ret.stockNote")}</span>
            </p>
            <Field
              label={t("ret.reason")}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
            <div className="row">
              <h3 className="sub-title">{t("ret.settle")}</h3>
              <Button size="sm" variant="text" onClick={suggest}>
                {t("ret.suggest")}
              </Button>
            </div>
            <div className="grid-4">
              {info.has_customer && (
                <Field
                  label={`${t("ret.reduceDebt")} (≤ ${money(info.unpaid)})`}
                  className="ltr"
                  inputMode="numeric"
                  value={split.reduce}
                  onChange={(e) => setSplit({ ...split, reduce: e.target.value })}
                />
              )}
              <Field
                label={`${t("ret.cashRefund")} (≤ ${money(info.refundable)})`}
                className="ltr"
                inputMode="numeric"
                value={split.cash}
                onChange={(e) => setSplit({ ...split, cash: e.target.value })}
              />
              {info.has_customer && (
                <Field
                  label={t("ret.customerCredit")}
                  className="ltr"
                  inputMode="numeric"
                  value={split.credit}
                  onChange={(e) => setSplit({ ...split, credit: e.target.value })}
                />
              )}
            </div>
            <InlineError message={error ?? quoteMessage} />
            <div className="row-end">
              <Button variant="primary" onClick={submit} disabled={busy}>
                {t("ret.submit")}
              </Button>
            </div>
          </div>
        )}
      </section>
      {info.returns.length > 0 && (
        <section className="card">
          <h2 className="card-title">{t("ret.history")}</h2>
          <DataTable
            empty="—"
            columns={[
              { key: "number", label: t("sales.number") },
              { key: "at", label: t("stmt.date") },
              { key: "split", label: t("ret.settle") },
              { key: "total", label: t("ret.value"), align: "end" },
            ]}
            rows={info.returns.map((r) => ({
              id: r.id,
              cells: {
                number: <span className="ltr">{r.number}</span>,
                at: <span className="ltr">{dateTime(r.posted_at)}</span>,
                split:
                  [
                    r.reduce_debt ? `${t("ret.reduceDebt")} ${money(r.reduce_debt)}` : "",
                    r.cash_refund ? `${t("ret.cashRefund")} ${money(r.cash_refund)}` : "",
                    r.customer_credit
                      ? `${t("ret.customerCredit")} ${money(r.customer_credit)}`
                      : "",
                  ]
                    .filter(Boolean)
                    .join(" · ") + ` — ${r.reason}`,
                total: <MoneyValue amount={r.total} />,
              },
            }))}
          />
        </section>
      )}
    </AppShell>
  );
}
