import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { BigAmountInput, Field, InlineError, MoneyValue, StatusBadge } from "../components/ui";
import { dateTime, parseAmount } from "../format";
import { get, HttpError, newKey, post } from "../http";
import { t } from "../i18n";
import { canSell, useSession } from "../session";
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
  const diff = shift && countedValue !== null ? countedValue - shift.expected_cash : null;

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
      setShift(null);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
      if (err instanceof HttpError && err.status !== null) setKey(newKey());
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
          <Button onClick={() => navigate("/dashboard")}>{t("common.done")}</Button>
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
          <p>
            {t("shift.by")} {shift.opened_by} —{" "}
            <span className="ltr">{dateTime(shift.opened_at)}</span>
          </p>
          <h3 className="sub-title">{t("shift.inDrawer")}</h3>
          <dl className="facts">
            <dt>{t("pos.openingCash")}</dt>
            <dd>
              <MoneyValue amount={shift.opening_cash} />
            </dd>
            <dt>{t("shift.cashSales")}</dt>
            <dd>
              <MoneyValue amount={shift.cash_sales} />
            </dd>
            <dt>{t("shift.collections")}</dt>
            <dd>
              <MoneyValue amount={shift.collections_cash} />
            </dd>
            <dt>{t("shift.refunds")}</dt>
            <dd>
              <MoneyValue amount={shift.refunds} />
            </dd>
            <dt>
              <strong>{t("shift.expected")}</strong>
            </dt>
            <dd>
              <MoneyValue amount={shift.expected_cash} big />
            </dd>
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
                <BigAmountInput label={t("shift.counted")} value={counted} onChange={setCounted} />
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
                <Button
                  variant="primary"
                  size="lg"
                  onClick={close}
                  disabled={busy || counted === ""}
                >
                  {busy ? t("backup.running") : t("shift.close")}
                </Button>
              </div>
            )}
          </aside>
        )}
      </div>
    </AppShell>
  );
}
