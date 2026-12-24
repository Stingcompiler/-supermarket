import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  BigAmountInput,
  DataTable,
  Field,
  InlineError,
  MoneyValue,
  SelectField,
  StatusBadge,
} from "../components/ui";
import { dateTime, parseAmount } from "../format";
import { get, HttpError, newKey, post } from "../http";
import { t } from "../i18n";
import { can, canSell, useSession } from "../session";
import type { ShiftPreview } from "../types";

interface BackupOutcome {
  destination: string;
  ok: boolean;
  detail?: string;
}

interface CloseResult {
  summary: Record<string, number | string>;
  backup: BackupOutcome[] | null;
}

export function OpenShiftForm({ onOpened }: { onOpened: (s: ShiftPreview) => void }) {
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [key] = useState(newKey);
  const submit = async () => {
    const value = parseAmount(amount);
    if (value === null) return setError(t("common.invalidAmount"));
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ shift: ShiftPreview }>(
        "/api/shift/open/",
        { opening_cash: value },
        key,
      );
      onOpened(r.shift);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <BigAmountInput
        label={t("shift.openingCash")}
        value={amount}
        onChange={setAmount}
        autoFocus
      />
      <InlineError message={error} />
      <Button variant="primary" size="lg" type="submit" disabled={busy}>
        {t("shift.open")}
      </Button>
    </form>
  );
}

export function ShiftScreen() {
  const navigate = useNavigate();
  const { user, readOnly } = useSession();
  const [shift, setShift] = useState<ShiftPreview | null | undefined>(undefined);
  const [counted, setCounted] = useState("");
  const [reason, setReason] = useState("");
  const [result, setResult] = useState<CloseResult | null>(null);
  const [closedId, setClosedId] = useState<string | null>(null);
  const [printNote, setPrintNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState(newKey);
  const load = useCallback(() => {
    get<{ shift: ShiftPreview | null }>("/api/shift/current/")
      .then((r) => setShift(r.shift))
      .catch(() => setShift(null));
  }, []);
  useEffect(load, [load]);

  const countedValue = parseAmount(counted);
  // الخادم يحجب أرقام الدرج عن الكاشير؛ تظهر بعد تثبيت العدّ (يُسجَّل في سجل العمليات)
  const [revealed, setRevealed] = useState<ShiftPreview | null>(null);
  const blind = !!shift && shift.expected_cash === null;
  const drawer = blind ? revealed : shift;
  const expected = drawer?.expected_cash ?? null;
  const diff = expected !== null && countedValue !== null ? countedValue - expected : null;

  const count = async () => {
    if (!shift) return;
    if (countedValue === null) return setError(t("common.invalidAmount"));
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ shift: ShiftPreview }>(`/api/shift/${shift.id}/count/`, {
        counted_cash: countedValue,
      });
      setRevealed(r.shift);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const close = async () => {
    if (!shift) return;
    if (countedValue === null) return setError(t("common.invalidAmount"));
    if (diff !== 0 && !reason.trim()) return setError(t("shift.reason"));
    setBusy(true);
    setError(null);
    try {
      const r = await post<CloseResult>(
        `/api/shift/${shift.id}/close/`,
        { counted_cash: countedValue, reason: reason.trim() },
        key,
        120000,
      );
      setResult(r);
      setClosedId(shift.id);
      setShift(null);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
      if (err instanceof HttpError && err.status !== null) {
        setKey(newKey());
        setRevealed(null); // قد تكون حركة جديدة غيّرت المتوقع: يُعاد العدّ
      }
    } finally {
      setBusy(false);
    }
  };

  if (shift === undefined)
    return (
      <AppShell title={t("shift.title")}>
        <p>{t("common.loading")}</p>
      </AppShell>
    );

  if (result) {
    const s = result.summary;
    return (
      <AppShell title={t("shift.title")}>
        <Alert tone="success" title={`${t("shift.closed")} ${s.shift_number}`} />
        <section className="card">
          <dl className="facts">
            <dt>{t("shift.expected")}</dt>
            <dd>
              <MoneyValue amount={Number(s.expected_cash)} />
            </dd>
            <dt>{t("shift.counted")}</dt>
            <dd>
              <MoneyValue amount={Number(s.counted_cash)} />
            </dd>
            <dt>{t("shift.diff")}</dt>
            <dd>
              <MoneyValue amount={Number(s.difference)} />
            </dd>
            <dt>{t("shift.salesTotal")}</dt>
            <dd>
              <MoneyValue amount={Number(s.sales_total)} />
            </dd>
            <dt>{t("shift.creditSales")}</dt>
            <dd>
              <MoneyValue amount={Number(s.credit_sales)} />
            </dd>
            <dt>{t("shift.bankPending")}</dt>
            <dd>
              <MoneyValue amount={Number(s.bank_pending)} />
            </dd>
          </dl>
        </section>
        <section className="card">
          <h2 className="card-title">{t("shift.backupResult")}</h2>
          {(result.backup ?? []).map((b) => (
            <p key={b.destination}>
              <StatusBadge tone={b.ok ? "success" : "danger"}>
                {b.ok ? t("shift.backupOk") : t("shift.backupFailed")}
              </StatusBadge>{" "}
              {b.destination === "local" ? t("backup.local") : t("backup.volume")} {b.detail ?? ""}
            </p>
          ))}
        </section>
        <div className="row">
          {closedId && (
            <Button
              onClick={async () => {
                try {
                  await post(`/api/shift/${closedId}/print/`, {});
                  setPrintNote(t("pay.printed"));
                } catch (err) {
                  setPrintNote(err instanceof HttpError ? err.message : String(err));
                }
              }}
            >
              {t("shift.printSummary")}
            </Button>
          )}
          <Button onClick={() => navigate("/dashboard")}>{t("common.done")}</Button>
          {printNote && <span role="status">{printNote}</span>}
        </div>
      </AppShell>
    );
  }

  if (!shift) {
    return (
      <AppShell title={t("shift.title")}>
        <section className="card narrow">
          <h2 className="card-title">{t("dash.shiftNone")}</h2>
          {!readOnly && canSell(user) && <OpenShiftForm onOpened={() => navigate("/pos")} />}
        </section>
      </AppShell>
    );
  }

  const otherCashier = user?.role === "cashier" && shift.opened_by_id !== user.id;
  return (
    <AppShell title={t("shift.title")}>
      <div className="split">
        <section className="card split-main">
          <h2 className="card-title">
            {t("shift.current")} <span className="ltr">{shift.number}</span>
          </h2>
          {!readOnly && can(user, "cash.out") && (
            <CashOutPanel shiftId={shift.id} onChanged={load} />
          )}
          <p>
            {t("shift.by")} {shift.opened_by} —{" "}
            <span className="ltr">{dateTime(shift.opened_at)}</span>
          </p>
          <h3 className="sub-title">{t("shift.inDrawer")}</h3>
          {!drawer && <p className="hint">{t("shift.blindHint")}</p>}
          <dl className="facts">
            <dt>{t("pos.openingCash")}</dt>
            <dd>
              <MoneyValue amount={shift.opening_cash} />
            </dd>
            {drawer && (
              <>
                <dt>{t("shift.cashSales")}</dt>
                <dd>
                  <MoneyValue amount={drawer.cash_sales ?? 0} />
                </dd>
                <dt>{t("shift.collections")}</dt>
                <dd>
                  <MoneyValue amount={drawer.collections_cash ?? 0} />
                </dd>
                <dt>{t("shift.refunds")}</dt>
                <dd>
                  <MoneyValue amount={drawer.refunds ?? 0} />
                </dd>
                {/* كل حركة تخرج من الدرج لها سطر يفسّر النقد المتوقع (3-U1) */}
                {!!drawer.expenses && (
                  <>
                    <dt>{t("shift.expenses")}</dt>
                    <dd>
                      <MoneyValue amount={drawer.expenses} />
                    </dd>
                  </>
                )}
                {!!drawer.withdrawals && (
                  <>
                    <dt>{t("shift.withdrawals")}</dt>
                    <dd>
                      <MoneyValue amount={drawer.withdrawals} />
                    </dd>
                  </>
                )}
                {!!drawer.supplier_payments && (
                  <>
                    <dt>{t("shift.supplierPayments")}</dt>
                    <dd>
                      <MoneyValue amount={drawer.supplier_payments} />
                    </dd>
                  </>
                )}
                <dt>
                  <strong>{t("shift.expected")}</strong>
                </dt>
                <dd>
                  <MoneyValue amount={expected ?? 0} big />
                </dd>
              </>
            )}
          </dl>
          <h3 className="sub-title">{t("shift.outside")}</h3>
          <dl className="facts">
            <dt>{t("shift.creditSales")}</dt>
            <dd>
              <MoneyValue amount={shift.credit_sales} />
            </dd>
            <dt>{t("shift.bankPending")}</dt>
            <dd>
              <MoneyValue amount={shift.bank_pending} />{" "}
              <StatusBadge tone="warning">{t("stmt.pending")}</StatusBadge>
            </dd>
            <dt>{t("shift.bankConfirmed")}</dt>
            <dd>
              <MoneyValue amount={shift.bank_confirmed} />
            </dd>
            <dt>{t("shift.salesCount")}</dt>
            <dd className="ltr">{shift.sales_count}</dd>
          </dl>
        </section>
        {!readOnly && canSell(user) && (
          <aside className="card split-side">
            <h2 className="card-title">{t("shift.close")}</h2>
            {otherCashier ? (
              <p>{t("shift.otherCashier")}</p>
            ) : (
              <div className="stack">
                <BigAmountInput
                  label={t("shift.counted")}
                  value={counted}
                  onChange={setCounted}
                  disabled={!!revealed}
                />
                <p className="hint">{t("shift.countHint")}</p>
                {diff !== null && (
                  <p>
                    {t("shift.diff")}: <MoneyValue amount={diff} />{" "}
                    <StatusBadge tone={diff === 0 ? "success" : "warning"}>
                      {diff === 0
                        ? t("shift.zero")
                        : diff < 0
                          ? t("shift.shortage")
                          : t("shift.overage")}
                    </StatusBadge>
                  </p>
                )}
                {diff !== null && diff !== 0 && (
                  <Field
                    label={t("shift.reason")}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                )}
                <InlineError message={error} />
                {drawer ? (
                  <>
                    <Button
                      variant="primary"
                      size="lg"
                      onClick={close}
                      disabled={busy || counted === ""}
                    >
                      {busy ? t("backup.running") : t("shift.close")}
                    </Button>
                    {revealed && (
                      <Button variant="text" onClick={() => setRevealed(null)} disabled={busy}>
                        {t("shift.recount")}
                      </Button>
                    )}
                  </>
                ) : (
                  <Button
                    variant="primary"
                    size="lg"
                    onClick={count}
                    disabled={busy || counted === ""}
                  >
                    {t("shift.confirmCount")}
                  </Button>
                )}
              </div>
            )}
          </aside>
        )}
      </div>
    </AppShell>
  );
}

interface CashOutRow {
  id: string;
  number: string;
  status: string;
  kind: "expense" | "withdrawal";
  amount: number;
  category: string;
  reason: string;
  by: string;
  at: string;
}

function CashOutPanel({ shiftId, onChanged }: { shiftId: string; onChanged: () => void }) {
  const [rows, setRows] = useState<CashOutRow[]>([]);
  const [f, setF] = useState({ kind: "expense", amount: "", category: "", reason: "" });
  const [error, setError] = useState<string | null>(null);
  const [reversing, setReversing] = useState<{ id: string; reason: string } | null>(null);
  const load = useCallback(() => {
    get<CashOutRow[]>(`/api/cash-outs/?shift=${shiftId}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [shiftId]);
  useEffect(load, [load]);
  const submit = async () => {
    const value = parseAmount(f.amount);
    if (value === null || value < 1) return setError(t("common.invalidAmount"));
    if (!f.reason.trim()) return setError(t("cash.reason"));
    setError(null);
    try {
      await post("/api/cash-outs/", { ...f, amount: value }, newKey());
      setF({ kind: "expense", amount: "", category: "", reason: "" });
      load();
      onChanged();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };
  return (
    <div className="stack">
      <h3 className="sub-title">{t("cash.title")}</h3>
      <div className="grid-4">
        <SelectField
          label={t("stmt.type")}
          value={f.kind}
          onChange={(e) => setF({ ...f, kind: e.target.value })}
        >
          <option value="expense">{t("cash.expense")}</option>
          <option value="withdrawal">{t("cash.withdrawal")}</option>
        </SelectField>
        <Field
          label={t("cash.amount")}
          className="ltr"
          inputMode="numeric"
          value={f.amount}
          onChange={(e) => setF({ ...f, amount: e.target.value })}
        />
        <Field
          label={t("cash.category")}
          value={f.category}
          onChange={(e) => setF({ ...f, category: e.target.value })}
        />
        <Field
          label={t("cash.reason")}
          value={f.reason}
          onChange={(e) => setF({ ...f, reason: e.target.value })}
        />
      </div>
      <InlineError message={error} />
      <div className="row-end">
        <Button onClick={submit}>{t("cash.add")}</Button>
      </div>
      <DataTable
        empty={t("cash.empty")}
        columns={[
          { key: "number", label: t("stmt.doc") },
          { key: "kind", label: t("stmt.type") },
          { key: "reason", label: t("cash.reason") },
          { key: "amount", label: t("cash.amount"), align: "end" },
          { key: "actions", label: "" },
        ]}
        rows={rows.map((r) => ({
          id: r.id,
          cells: {
            number: <span className="ltr">{r.number}</span>,
            kind: (
              <>
                {t(r.kind === "expense" ? "cash.expense" : "cash.withdrawal")}
                {r.status === "reversed" && (
                  <>
                    {" "}
                    <StatusBadge tone="neutral">{t("cash.reversed")}</StatusBadge>
                  </>
                )}
              </>
            ),
            reason: `${r.category ? `${r.category} — ` : ""}${r.reason}`,
            amount: <MoneyValue amount={r.amount} />,
            actions:
              r.status === "posted" && r.amount > 0 ? (
                reversing?.id === r.id ? (
                  <span className="row">
                    <input
                      className="cell-input"
                      aria-label={t("cash.reverseReason")}
                      value={reversing.reason}
                      onChange={(e) => setReversing({ id: r.id, reason: e.target.value })}
                    />
                    <Button
                      size="sm"
                      variant="danger"
                      disabled={!reversing.reason.trim()}
                      onClick={async () => {
                        try {
                          await post(
                            `/api/cash-outs/${r.id}/reverse/`,
                            { reason: reversing.reason },
                            newKey(),
                          );
                          setReversing(null);
                          load();
                          onChanged();
                        } catch (err) {
                          setError(err instanceof HttpError ? err.message : String(err));
                        }
                      }}
                    >
                      {t("cash.reverse")}
                    </Button>
                  </span>
                ) : (
                  <Button
                    size="sm"
                    variant="text"
                    onClick={() => setReversing({ id: r.id, reason: "" })}
                  >
                    {t("cash.reverse")}
                  </Button>
                )
              ) : null,
          },
        }))}
      />
    </div>
  );
}
