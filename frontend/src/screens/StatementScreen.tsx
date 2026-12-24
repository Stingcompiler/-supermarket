import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  BigAmountInput,
  DataTable,
  Dialog,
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
import { CustomerForm } from "./CustomersScreen";
import { DuplicateUses, type ReferenceUse } from "./pos/PosScreen";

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
  id?: string;
  affects_balance?: boolean;
}

interface Transfer {
  id: string;
  sale_number: string;
  amount: number;
  reference: string;
  received_by: string;
  at: string;
  duplicate_of?: string[];
}

interface Statement {
  customer: Customer;
  rows: Row[];
  pending_transfers: Transfer[];
  open_entries: { id: string; ref: string; amount: number; remaining: number; due_date: string }[];
}

interface ReceiptResult {
  id: string;
  number: string;
  amount: number;
  allocated: number;
  credit: number;
  debt_after: number;
}

export function StatementScreen() {
  const { id } = useParams();
  const { user, readOnly, status } = useSession();
  const [st, setSt] = useState<Statement | null>(null);
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<"cash" | "bank">("cash");
  const [reference, setReference] = useState("");
  const [receivedBy, setReceivedBy] = useState("");
  const [duplicate, setDuplicate] = useState<ReferenceUse[] | null>(null);
  const [manual, setManual] = useState(false);
  const [alloc, setAlloc] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ReceiptResult | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState(newKey);
  const [dialog, setDialog] = useState<
    | null
    | "waive"
    | "opening"
    | "edit"
    | { reverse: Row }
    | { transfer: Transfer; decision: "confirmed" | "rejected" }
  >(null);
  const [deciding, setDeciding] = useState(false);
  const [printNote, setPrintNote] = useState<string | null>(null);

  const load = useCallback(() => {
    get<Statement>(`/api/customers/${id}/statement/`)
      .then(setSt)
      .catch(() => setSt(null));
  }, [id]);
  useEffect(load, [load]);

  const pay = async (confirmDuplicate = false) => {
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
        {
          amount: value,
          method,
          reference: reference.trim(),
          received_by: method === "bank" ? receivedBy.trim() : "",
          allocations,
          confirm_duplicate_reference: confirmDuplicate,
        },
        key,
      );
      setResult(r);
      setAmount("");
      setReference("");
      setReceivedBy("");
      setDuplicate(null);
      setAlloc({});
      setKey(newKey());
      load();
    } catch (err) {
      if (err instanceof HttpError && err.code === "duplicate_reference") {
        setDuplicate((err.body.uses as ReferenceUse[] | undefined) ?? []);
        return;
      }
      // بلا رد: نعيد المحاولة بنفس المفتاح فلا يتكرر السند
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setNote(null);
    setError(null);
    try {
      await fn();
      setNote(ok);
      setDialog(null);
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  const decide = async (
    paymentId: string,
    decision: "confirmed" | "rejected",
    sawDuplicate: boolean,
  ) => {
    setDeciding(true);
    try {
      await post(
        `/api/bank-payments/${paymentId}/decision/`,
        { decision, confirm_duplicate_reference: sawDuplicate },
        newKey(),
      );
      setNote(decision === "confirmed" ? t("pay.transferConfirmed") : t("pay.transferRejected"));
      setDialog(null);
      load();
    } catch (err) {
      setNote(err instanceof HttpError ? err.message : String(err));
    } finally {
      setDeciding(false);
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
    <AppShell
      title={`${t("stmt.title")} — ${c.name}`}
      actions={<Button onClick={() => window.print()}>{t("stmt.printA4")}</Button>}
    >
      {/* رأس الورقة A4 (وثيقة التصميم 9، الصف 13): يظهر في الطباعة فقط */}
      <div className="print-only print-head">
        <h2>
          {status?.store_name} — {t("stmt.title")}
        </h2>
        <p>
          {c.name}
          {c.phone && (
            <>
              {" · "}
              <span className="ltr">{c.phone}</span>
            </>
          )}
          {" · "}
          {t("common.asOf")} <span className="ltr">{dateTime(new Date().toISOString())}</span>
        </p>
      </div>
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
      {!readOnly && (
        <div className="row no-print">
          {(isSupervisor(user) || can(user, "customer.credit")) && (
            <Button onClick={() => setDialog("edit")}>{t("cust.edit")}</Button>
          )}
          {c.credit > 0 && c.receivable > 0 && can(user, "credit.apply") && (
            <Button
              onClick={() =>
                act(
                  () => post(`/api/customers/${id}/apply-credit/`, {}, newKey()),
                  t("stmt.creditApplied"),
                )
              }
            >
              {t("stmt.applyCredit")}
            </Button>
          )}
          {c.receivable > 0 && can(user, "debt.waive") && (
            <Button variant="danger" onClick={() => setDialog("waive")}>
              {t("stmt.waive")}
            </Button>
          )}
          {can(user, "opening_balance.post") && (
            <Button onClick={() => setDialog("opening")}>{t("stmt.opening")}</Button>
          )}
        </div>
      )}
      {dialog === "edit" && (
        <CustomerForm
          customer={c}
          onClose={() => setDialog(null)}
          onSaved={() => {
            setDialog(null);
            setError(null);
            setNote(t("cust.saved"));
            load();
          }}
        />
      )}
      <div className="split">
        <section className="card split-main">
          {note && <Alert tone="success" title={note} />}
          <InlineError message={dialog ? null : error} />
          {st.pending_transfers.map((p) => (
            <div key={p.id} className="ledger-pending" data-tone="warning">
              <StatusBadge tone="warning">{t("stmt.pending")}</StatusBadge>
              <span className="ltr">{p.sale_number}</span>
              <MoneyValue amount={p.amount} />
              <span className="ltr">{p.reference}</span>
              {!!p.duplicate_of?.length && (
                <StatusBadge tone="danger">{t("pay.duplicateBadge")}</StatusBadge>
              )}
              {!readOnly && can(user, "bank.confirm") && (
                <span className="row">
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => setDialog({ transfer: p, decision: "confirmed" })}
                  >
                    {t("pay.confirmTransfer")}
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={() => setDialog({ transfer: p, decision: "rejected" })}
                  >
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
              { key: "actions", label: "" },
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
                    {r.affects_balance === false && (
                      <>
                        {" "}
                        <StatusBadge tone="info">{t("stmt.transfer")}</StatusBadge>
                      </>
                    )}
                  </>
                ),
                amount: <MoneyValue amount={r.amount} />,
                after: <MoneyValue amount={r.balance_after} />,
                actions:
                  !readOnly &&
                  r.type === "receipt" &&
                  r.status === "posted" &&
                  r.amount < 0 &&
                  ["collection", "credit_applied", "write_off"].includes(r.kind) &&
                  can(user, r.kind === "write_off" ? "debt.waive" : "sale.return") ? (
                    <Button size="sm" variant="text" onClick={() => setDialog({ reverse: r })}>
                      {t("stmt.reverseReceipt")}
                    </Button>
                  ) : null,
              },
            }))}
          />
        </section>
        {!readOnly && canSell(user) && (
          <aside className="card split-side no-print">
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
                <div className="row">
                  <Button
                    onClick={async () => {
                      try {
                        await post(`/api/receipts/${result.id}/print/`, {});
                        setPrintNote(t("pay.printed"));
                      } catch (err) {
                        setPrintNote(err instanceof HttpError ? err.message : String(err));
                      }
                    }}
                  >
                    {t("pay.printReceipt")}
                  </Button>
                  <Button
                    onClick={() => {
                      setResult(null);
                      setPrintNote(null);
                    }}
                  >
                    {t("common.done")}
                  </Button>
                </div>
                {printNote && <p>{printNote}</p>}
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
                    onChange={(e) => {
                      setReference(e.target.value);
                      setDuplicate(null);
                    }}
                  />
                )}
                {method === "bank" && (
                  <Field
                    label={t("pay.receivedBy")}
                    value={receivedBy}
                    onChange={(e) => setReceivedBy(e.target.value)}
                  />
                )}
                {method === "bank" && duplicate && (
                  <Alert tone="warning" title={t("pos.duplicateRef")}>
                    <DuplicateUses uses={duplicate} />
                    <Button variant="danger" onClick={() => pay(true)} disabled={busy}>
                      {t("pos.duplicateContinue")}
                    </Button>
                  </Alert>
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
                <Button variant="primary" size="lg" onClick={() => pay()} disabled={busy}>
                  {t("pay.submit")}
                </Button>
              </div>
            )}
          </aside>
        )}
      </div>
      {dialog === "waive" && (
        <WaiveDialog
          customerId={id!}
          max={c.receivable}
          error={error}
          onClose={() => setDialog(null)}
          onSubmit={(amount, reason) =>
            act(
              () => post(`/api/customers/${id}/waive/`, { amount, reason }, newKey()),
              t("stmt.waived"),
            )
          }
        />
      )}
      {dialog === "opening" && (
        <OpeningBalanceDialog
          target={{ customer_id: id! }}
          error={error}
          onClose={() => setDialog(null)}
          onSubmit={(body) =>
            act(() => post("/api/opening-balances/", body, newKey()), t("stmt.openingDone"))
          }
        />
      )}
      {dialog !== null && typeof dialog === "object" && "transfer" in dialog && (
        <Dialog
          title={
            dialog.decision === "confirmed" ? t("pay.confirmTransfer") : t("pay.rejectTransfer")
          }
          tone={dialog.decision === "rejected" ? "danger" : undefined}
          busy={deciding}
          onClose={() => setDialog(null)}
          footer={
            <div className="row-end">
              <Button variant="text" onClick={() => setDialog(null)} disabled={deciding}>
                {t("common.cancel")}
              </Button>
              <Button
                variant={dialog.decision === "rejected" ? "danger" : "primary"}
                loading={deciding}
                onClick={() =>
                  decide(
                    dialog.transfer.id,
                    dialog.decision,
                    !!dialog.transfer.duplicate_of?.length,
                  )
                }
              >
                {dialog.decision === "confirmed"
                  ? t("pay.confirmTransfer")
                  : t("pay.rejectTransfer")}
              </Button>
            </div>
          }
        >
          <dl className="facts">
            <dt>{t("sales.number")}</dt>
            <dd className="ltr">{dialog.transfer.sale_number}</dd>
            <dt>{t("stmt.amount")}</dt>
            <dd>
              <MoneyValue amount={dialog.transfer.amount} big />
            </dd>
            <dt>{t("pos.bankRef")}</dt>
            <dd className="ltr">{dialog.transfer.reference || "—"}</dd>
            <dt>{t("pay.receivedBy")}</dt>
            <dd>{dialog.transfer.received_by || "—"}</dd>
            <dt>{t("stmt.date")}</dt>
            <dd className="ltr">{dateTime(dialog.transfer.at)}</dd>
          </dl>
          {dialog.decision === "confirmed" && !!dialog.transfer.duplicate_of?.length && (
            <Alert tone="danger" title={t("pos.duplicateRef")}>
              <p>
                {t("pos.duplicateBody")}{" "}
                <span className="ltr">{dialog.transfer.duplicate_of.join(", ")}</span>
              </p>
            </Alert>
          )}
          <Alert
            tone={dialog.decision === "confirmed" ? "success" : "warning"}
            title={dialog.decision === "confirmed" ? t("pay.confirmEffect") : t("pay.rejectEffect")}
          />
        </Dialog>
      )}
      {dialog !== null && typeof dialog === "object" && "reverse" in dialog && (
        <ReverseDialog
          row={dialog.reverse}
          error={error}
          onClose={() => setDialog(null)}
          onSubmit={(reason) =>
            act(
              () => post(`/api/receipts/${dialog.reverse.id}/reverse/`, { reason }, newKey()),
              t("stmt.reversedOk"),
            )
          }
        />
      )}
    </AppShell>
  );
}

function WaiveDialog(props: {
  customerId: string;
  max: number;
  error: string | null;
  onClose: () => void;
  onSubmit: (amount: number, reason: string) => void;
}) {
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const value = parseAmount(amount);
  return (
    <Dialog
      title={t("stmt.waive")}
      onClose={props.onClose}
      tone="danger"
      footer={
        <Button
          variant="danger"
          disabled={!value || !reason.trim()}
          onClick={() => value && props.onSubmit(value, reason)}
        >
          {t("common.confirm")}
        </Button>
      }
    >
      <BigAmountInput
        label={`${t("stmt.waiveAmount")} (≤ ${money(props.max)})`}
        value={amount}
        onChange={setAmount}
      />
      <Field
        label={t("stmt.waiveReason")}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
      />
      <InlineError message={props.error} />
    </Dialog>
  );
}

export function OpeningBalanceDialog(props: {
  target: { customer_id?: string; supplier_id?: string };
  error: string | null;
  onClose: () => void;
  onSubmit: (body: Record<string, unknown>) => void;
}) {
  const [f, setF] = useState({
    amount: "",
    as_of: new Date().toISOString().slice(0, 10),
    due: "",
    note: "",
  });
  // وثيقة التصميم 9 (4b): تاريخ الاستحقاق «غير محدد» خيار صريح، والأعمار تبدأ حينها من تاريخ البدء
  const [noDue, setNoDue] = useState(true);
  const value = parseAmount(f.amount);
  return (
    <Dialog
      title={t("stmt.opening")}
      onClose={props.onClose}
      footer={
        <Button
          variant="primary"
          disabled={!value || !f.as_of || (!noDue && !f.due)}
          onClick={() =>
            value &&
            props.onSubmit({
              ...props.target,
              amount: value,
              as_of: f.as_of,
              due_date: noDue ? null : f.due || null,
              note: f.note,
            })
          }
        >
          {t("common.save")}
        </Button>
      }
    >
      <p className="hint">{t("stmt.openingHint")}</p>
      <BigAmountInput
        label={t("stmt.openingAmount")}
        value={f.amount}
        onChange={(v) => setF({ ...f, amount: v })}
      />
      <div className="grid-2">
        <Field
          label={t("stmt.openingAsOf")}
          type="date"
          className="ltr"
          value={f.as_of}
          onChange={(e) => setF({ ...f, as_of: e.target.value })}
        />
        <div className="stack">
          <label className="check">
            <input type="checkbox" checked={noDue} onChange={(e) => setNoDue(e.target.checked)} />
            {t("stmt.openingNoDue")}
          </label>
          {!noDue && (
            <Field
              label={t("stmt.openingDue")}
              type="date"
              className="ltr"
              value={f.due}
              onChange={(e) => setF({ ...f, due: e.target.value })}
            />
          )}
        </div>
      </div>
      <Field
        label={t("stmt.openingNote")}
        value={f.note}
        onChange={(e) => setF({ ...f, note: e.target.value })}
      />
      <InlineError message={props.error} />
    </Dialog>
  );
}

function ReverseDialog(props: {
  row: Row;
  error: string | null;
  onClose: () => void;
  onSubmit: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <Dialog
      title={`${t("stmt.reverseReceipt")} ${props.row.ref}`}
      onClose={props.onClose}
      tone="warning"
      footer={
        <Button variant="danger" disabled={!reason.trim()} onClick={() => props.onSubmit(reason)}>
          {t("stmt.reverseReceipt")}
        </Button>
      }
    >
      <p>
        <MoneyValue amount={-props.row.amount} />
      </p>
      <Field
        label={t("stmt.reverseReason")}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
      />
      <InlineError message={props.error} />
    </Dialog>
  );
}
