import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  BigAmountInput,
  DataTable,
  Field,
  InlineError,
  MetricCard,
  MoneyValue,
  StatusBadge,
} from "../components/ui";
import { dateOnly, dateTime, money, parseAmount } from "../format";
import { get, HttpError, newKey, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, canSell, isSupervisor, useSession } from "../session";
import type { Customer } from "../types";

interface Row {
  sequence: number;
  type: "entry" | "receipt";
  kind: string;
  method?: string;
  amount: number;
  ref: string;
  at: string;
  status?: string;
  balance_after: number;
}

interface Statement {
  customer: Customer;
  rows: Row[];
  pending_transfers: {
    id: string;
    sale_number: string;
    amount: number;
    reference: string;
    received_by: string;
    at: string;
  }[];
  open_entries: { id: string; ref: string; amount: number; remaining: number; due_date: string }[];
}

interface ReceiptResult {
  number: string;
  amount: number;
  allocated: number;
  credit: number;
  debt_after: number;
}

export function StatementScreen() {
  const { id } = useParams();
  const { user, readOnly } = useSession();
  const [st, setSt] = useState<Statement | null>(null);
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<"cash" | "bank">("cash");
  const [reference, setReference] = useState("");
  const [manual, setManual] = useState(false);
  const [alloc, setAlloc] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ReceiptResult | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState(newKey);

  const load = useCallback(() => {
    get<Statement>(`/api/customers/${id}/statement/`)
      .then(setSt)
      .catch(() => setSt(null));
  }, [id]);
  useEffect(load, [load]);

  const pay = async () => {
    const value = parseAmount(amount);
    if (value === null || value < 1) return setError(t("common.invalidAmount"));
    if (method === "bank" && !reference.trim()) return setError(t("pos.bankNeedsRef"));
    const allocations = manual
      ? Object.entries(alloc)
          .map(([entry_id, v]) => ({ entry_id, amount: parseAmount(v) ?? 0 }))
          .filter((a) => a.amount > 0)
      : undefined;
    setBusy(true);
    setError(null);
    try {
      const r = await post<ReceiptResult>(
        `/api/customers/${id}/receipts/`,
        { amount: value, method, reference: reference.trim(), allocations },
        key,
      );
      setResult(r);
      setAmount("");
      setReference("");
      setAlloc({});
      setKey(newKey());
      load();
    } catch (err) {
      // بلا رد: نعيد المحاولة بنفس المفتاح فلا يتكرر السند
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const decide = async (paymentId: string, decision: "confirmed" | "rejected") => {
    try {
      await post(`/api/bank-payments/${paymentId}/decision/`, { decision }, newKey());
      setNote(decision === "confirmed" ? t("pay.transferConfirmed") : t("pay.transferRejected"));
      load();
    } catch (err) {
      setNote(err instanceof HttpError ? err.message : String(err));
    }
  };

  if (!st)
    return (
      <AppShell title={t("stmt.title")}>
        <p>{t("common.loading")}</p>
      </AppShell>
    );
  const c = st.customer;
  const rowLabel = (r: Row): string => {
    const key = (
      r.type === "entry" ? `stmt.entry.${r.kind}` : `stmt.receipt.${r.kind}`
    ) as MessageKey;
    return t(key);
  };
  return (
    <AppShell title={`${t("stmt.title")} — ${c.name}`}>
      <div className="metrics">
        <MetricCard
          label={t("stmt.balance")}
          value={<MoneyValue amount={c.receivable} big />}
          note={`${t("cust.limit")}: ${money(c.credit_limit)}`}
        />
        <MetricCard
          label={t("stmt.credit")}
          value={<MoneyValue amount={c.credit} big />}
          note={t("dash.receivablesNote")}
        />
        <MetricCard
          label={t("stmt.pending")}
          value={<MoneyValue amount={c.pending_bank ?? 0} big />}
          note={t("dash.bankPendingNote")}
          tone={c.pending_bank ? "warning" : undefined}
        />
        <MetricCard
          label={t("stmt.overdue")}
          value={<MoneyValue amount={c.overdue ?? 0} big />}
          note={t("dash.receivablesNote")}
          tone={c.overdue ? "warning" : undefined}
        />
      </div>
      <div className="split">
        <section className="card split-main">
          {note && <Alert tone="success" title={note} />}
          {st.pending_transfers.map((p) => (
            <div key={p.id} className="ledger-pending" data-tone="warning">
              <StatusBadge tone="warning">{t("stmt.pending")}</StatusBadge>
              <span className="ltr">{p.sale_number}</span>
              <MoneyValue amount={p.amount} />
              <span className="ltr">{p.reference}</span>
              {!readOnly && can(user, "bank.confirm") && (
                <span className="row">
                  <Button size="sm" variant="primary" onClick={() => decide(p.id, "confirmed")}>
                    {t("pay.confirmTransfer")}
                  </Button>
                  <Button size="sm" variant="danger" onClick={() => decide(p.id, "rejected")}>
                    {t("pay.rejectTransfer")}
                  </Button>
                </span>
              )}
            </div>
          ))}
          <DataTable
            empty={t("stmt.empty")}
            columns={[
              { key: "at", label: t("stmt.date") },
              { key: "doc", label: t("stmt.doc") },
              { key: "type", label: t("stmt.type") },
              { key: "amount", label: t("stmt.amount"), align: "end" },
              { key: "after", label: t("stmt.after"), align: "end" },
            ]}
            rows={st.rows.map((r) => ({
              id: `${r.type}-${r.sequence}`,
              cells: {
                at: <span className="ltr">{dateTime(r.at)}</span>,
                doc: <span className="ltr">{r.ref}</span>,
                type: (
                  <>
                    {rowLabel(r)}
                    {r.status === "reversed" && (
                      <>
                        {" "}
                        <StatusBadge tone="neutral">{t("stmt.reversed")}</StatusBadge>
                      </>
                    )}
                  </>
                ),
                amount: <MoneyValue amount={r.amount} />,
                after: <MoneyValue amount={r.balance_after} />,
              },
            }))}
          />
        </section>
        {!readOnly && canSell(user) && (
          <aside className="card split-side">
            <h2 className="card-title">{t("pay.title")}</h2>
            {result ? (
              <div className="stack">
                <Alert tone="success" title={`${t("pay.result")} ${result.number}`}>
                  <dl className="facts">
                    <dt>{t("pay.allocated")}</dt>
                    <dd>
                      <MoneyValue amount={result.allocated} />
                    </dd>
                    {result.credit > 0 && (
                      <>
                        <dt>{t("pay.creditCreated")}</dt>
                        <dd>
                          <MoneyValue amount={result.credit} />
                        </dd>
                      </>
                    )}
                    <dt>{t("pay.debtAfter")}</dt>
                    <dd>
                      <MoneyValue amount={result.debt_after} />
                    </dd>
                  </dl>
                </Alert>
                <Button onClick={() => setResult(null)}>{t("common.done")}</Button>
              </div>
            ) : (
              <div className="stack">
                <BigAmountInput label={t("pay.amount")} value={amount} onChange={setAmount} />
                <div className="segmented" role="radiogroup" aria-label={t("pay.method")}>
                  {(["cash", "bank"] as const).map((m) => (
                    <button
                      key={m}
                      type="button"
                      role="radio"
                      aria-checked={method === m}
                      data-active={method === m ? "true" : undefined}
                      onClick={() => setMethod(m)}
                    >
                      {m === "cash" ? t("pos.cash") : t("pos.bank")}
                    </button>
                  ))}
                </div>
                <p className="hint">{method === "cash" ? t("pay.cashHint") : t("pay.bankHint")}</p>
                {method === "bank" && (
                  <Field
                    label={t("pos.bankRef")}
                    className="ltr"
                    value={reference}
                    onChange={(e) => setReference(e.target.value)}
                  />
                )}
                {isSupervisor(user) && st.open_entries.length > 0 && (
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={manual}
                      onChange={(e) => setManual(e.target.checked)}
                    />
                    {manual ? t("pay.manual") : `${t("pay.manual")} (${t("pay.auto")})`}
                  </label>
                )}
                {manual && (
                  <div className="alloc-list">
                    {st.open_entries.map((e) => (
                      <div key={e.id} className="alloc-row">
                        <span className="ltr">{e.ref}</span>
                        <span>
                          {t("pay.due")} <span className="ltr">{dateOnly(e.due_date)}</span>
                        </span>
                        <span>
                          {t("pay.remaining")} <MoneyValue amount={e.remaining} />
                        </span>
                        <input
                          className="ltr"
                          inputMode="numeric"
                          aria-label={e.ref}
                          value={alloc[e.id] ?? ""}
                          onChange={(ev) => setAlloc({ ...alloc, [e.id]: ev.target.value })}
                        />
                      </div>
                    ))}
                  </div>
                )}
                <InlineError message={error} />
                <Button variant="primary" size="lg" onClick={pay} disabled={busy}>
                  {t("pay.submit")}
                </Button>
              </div>
            )}
          </aside>
        )}
      </div>
    </AppShell>
  );
}
