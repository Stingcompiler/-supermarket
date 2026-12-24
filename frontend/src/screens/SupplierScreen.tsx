import { useCallback, useEffect, useRef, useState } from "react";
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
} from "../components/ui";
import { dateTime, parseAmount } from "../format";
import { get, HttpError, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, useSession } from "../session";
import { SupplierForm } from "./PurchasesScreen";
import { OpeningBalanceDialog } from "./StatementScreen";

interface Row {
  sequence: number;
  type: "entry" | "payment";
  kind: string;
  amount: number;
  ref: string;
  at: string;
  balance_after: number;
}

interface Statement {
  supplier: { id: string; name: string; phone: string; payable: number };
  rows: Row[];
}

export function SupplierScreen() {
  const { id } = useParams();
  const [st, setSt] = useState<Statement | null>(null);
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<"cash" | "bank">("cash");
  const [reference, setReference] = useState("");
  const [done, setDone] = useState<{ number: string; payable: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const key = useRef<string | null>(null);
  const [opening, setOpening] = useState(false);
  const [editing, setEditing] = useState(false);
  const { user, readOnly } = useSession();

  const load = useCallback(() => {
    get<Statement>(`/api/suppliers/${id}/statement/`)
      .then(setSt)
      .catch(() => setSt(null));
  }, [id]);
  useEffect(load, [load]);

  const pay = async () => {
    const value = parseAmount(amount);
    if (value === null || value < 1) return setError(t("common.invalidAmount"));
    if (method === "bank" && !reference.trim()) return setError(t("pos.bankNeedsRef"));
    if (!key.current) key.current = crypto.randomUUID();
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ result: { number: string; payable: number } }>(
        `/api/suppliers/${id}/payments/`,
        { amount: value, method, reference: reference.trim() },
        key.current,
      );
      key.current = null;
      setDone(r.result);
      setAmount("");
      setReference("");
      load();
    } catch (err) {
      // بلا رد من الخادم نُبقي المفتاح لإعادة الطلب نفسه دون تكرار الدفعة
      if (err instanceof HttpError && err.status !== null) key.current = null;
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  if (!st)
    return (
      <AppShell title={t("sup.statement")}>
        <p>{t("common.loading")}</p>
      </AppShell>
    );
  const label = (r: Row) =>
    t((r.type === "entry" ? `sup.entry.${r.kind}` : `sup.payment.${r.kind}`) as MessageKey);
  return (
    <AppShell title={`${t("sup.statement")} — ${st.supplier.name}`}>
      <div className="row">
        {!readOnly && can(user, "purchase.manage") && (
          <Button onClick={() => setEditing(true)}>{t("sup.edit")}</Button>
        )}
        {can(user, "opening_balance.post") && (
          <Button onClick={() => setOpening(true)}>{t("stmt.opening")}</Button>
        )}
      </div>
      {editing && (
        <SupplierForm
          supplier={st.supplier}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            load();
          }}
        />
      )}
      {opening && (
        <OpeningBalanceDialog
          target={{ supplier_id: id! }}
          error={error}
          onClose={() => setOpening(false)}
          onSubmit={async (body) => {
            try {
              await post("/api/opening-balances/", body, crypto.randomUUID());
              setOpening(false);
              load();
            } catch (err) {
              setError(err instanceof HttpError ? err.message : String(err));
            }
          }}
        />
      )}
      <div className="metrics">
        <MetricCard
          label={t("sup.payable")}
          value={<MoneyValue amount={st.supplier.payable} big />}
          note={t("dash.receivablesNote")}
        />
      </div>
      <div className="split">
        <section className="card split-main">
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
                type: label(r),
                amount: <MoneyValue amount={r.amount} />,
                after: <MoneyValue amount={r.balance_after} />,
              },
            }))}
          />
        </section>
        <aside className="card split-side stack">
          <h2 className="card-title">{t("sup.pay")}</h2>
          {done && (
            <Alert tone="success" title={`${t("sup.paid")} ${done.number}`}>
              <p>
                {t("sup.payableAfter")}: <MoneyValue amount={done.payable} />
              </p>
            </Alert>
          )}
          <BigAmountInput label={t("sup.payAmount")} value={amount} onChange={setAmount} />
          <div className="segmented" role="radiogroup">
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
          <p className="hint">{method === "cash" ? t("sup.cashHint") : t("sup.bankHint")}</p>
          {method === "bank" && (
            <Field
              label={t("pos.bankRef")}
              className="ltr"
              value={reference}
              onChange={(e) => setReference(e.target.value)}
            />
          )}
          <InlineError message={error} />
          <Button
            variant="primary"
            size="lg"
            onClick={pay}
            disabled={busy || st.supplier.payable <= 0}
          >
            {t("sup.paySubmit")}
          </Button>
        </aside>
      </div>
    </AppShell>
  );
}
