import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  DataTable,
  Dialog,
  Field,
  FilterPills,
  InlineError,
  MetricCard,
  MoneyValue,
  StatusBadge,
} from "../components/ui";
import { parseAmount } from "../format";
import { get, HttpError, patch, post } from "../http";
import { t } from "../i18n";
import { can, isSupervisor, useSession } from "../session";
import type { Customer } from "../types";

type Filter = "all" | "debt" | "overdue";

/** إنشاء عميل، أو تعديله إن مُرّر `customer` (يُرسل ما تغيّر فقط). */
export function CustomerForm({
  customer,
  onClose,
  onSaved,
}: {
  customer?: Customer;
  onClose: () => void;
  onSaved: (c: Customer) => void;
}) {
  const { user } = useSession();
  const [f, setF] = useState({
    name: customer?.name ?? "",
    phone: customer?.phone ?? "",
    area: customer?.area ?? "",
    credit: customer?.credit_allowed ?? false,
    suspended: customer?.credit_suspended ?? false,
    limit: String(customer?.credit_limit ?? 0),
    days: String(customer?.credit_days ?? 30),
  });
  // الخادم يفرض هذا كله: البيانات للمشرف، والسقف القائم للمالك وحده
  const canIdentity = !customer || isSupervisor(user);
  const canLimit = !customer || user?.role === "owner";
  const [similar, setSimilar] = useState<Customer[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (confirmSimilar = false) => {
    const limit = parseAmount(f.limit);
    if (!f.name.trim()) return setError(t("common.required"));
    if (limit === null) return setError(t("common.invalidAmount"));
    setBusy(true);
    setError(null);
    try {
      const values = {
        name: f.name.trim(),
        phone: f.phone.trim(),
        area: f.area.trim(),
        credit_allowed: f.credit,
        credit_days: Number(f.days) || 30,
      };
      if (customer) {
        const next = { ...values, credit_suspended: f.suspended, credit_limit: limit };
        const changed = Object.fromEntries(
          Object.entries(next).filter(([k, v]) => customer[k as keyof Customer] !== v),
        );
        if (!Object.keys(changed).length) return onClose();
        onSaved(
          await patch<Customer>(`/api/customers/${customer.id}/`, {
            ...changed,
            confirm_similar: confirmSimilar,
          }),
        );
        return;
      }
      onSaved(
        await post<Customer>("/api/customers/", {
          ...values,
          credit_limit: f.credit ? limit : 0,
          confirm_similar: confirmSimilar,
        }),
      );
    } catch (err) {
      if (err instanceof HttpError && err.code === "similar")
        setSimilar(err.body.similar as Customer[]);
      else setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={t(customer ? "cust.edit" : "cust.add")}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          {similar ? (
            <Button variant="primary" onClick={() => submit(true)} disabled={busy}>
              {t(customer ? "cust.saveAnyway" : "cust.createAnyway")}
            </Button>
          ) : (
            <Button variant="primary" onClick={() => submit(false)} disabled={busy}>
              {t("common.save")}
            </Button>
          )}
        </>
      }
    >
      <div className="grid-2">
        <Field
          label={t("cust.name")}
          value={f.name}
          disabled={!canIdentity}
          onChange={(e) => {
            setSimilar(null);
            setF({ ...f, name: e.target.value });
          }}
        />
        <Field
          label={t("cust.phone")}
          className="ltr"
          value={f.phone}
          disabled={!canIdentity}
          onChange={(e) => {
            setSimilar(null);
            setF({ ...f, phone: e.target.value });
          }}
        />
        <Field
          label={t("cust.area")}
          value={f.area}
          disabled={!canIdentity}
          onChange={(e) => setF({ ...f, area: e.target.value })}
        />
      </div>
      {can(user, "customer.credit") && (
        <>
          <label className="check">
            <input
              type="checkbox"
              checked={f.credit}
              onChange={(e) => setF({ ...f, credit: e.target.checked })}
            />
            {t("cust.creditAllowed")}
          </label>
          {f.credit && (
            <div className="grid-2">
              <Field
                label={t("cust.creditLimit")}
                className="ltr"
                inputMode="numeric"
                value={f.limit}
                disabled={!canLimit}
                hint={canLimit ? undefined : t("cust.limitOwnerOnly")}
                onChange={(e) => setF({ ...f, limit: e.target.value })}
              />
              <Field
                label={t("cust.creditDays")}
                className="ltr"
                inputMode="numeric"
                value={f.days}
                onChange={(e) => setF({ ...f, days: e.target.value })}
              />
              {customer && (
                <label className="check">
                  <input
                    type="checkbox"
                    checked={f.suspended}
                    onChange={(e) => setF({ ...f, suspended: e.target.checked })}
                  />
                  {t("cust.creditSuspended")}
                </label>
              )}
            </div>
          )}
        </>
      )}
      {similar && (
        <div className="alert" data-tone="warning" role="status">
          <p className="alert-title">{t("cust.similarTitle")}</p>
          <p>{t("cust.similarBody")}</p>
          <ul>
            {similar.map((s) => (
              <li key={s.id}>
                {s.name} — <span className="ltr">{s.phone}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <InlineError message={error} />
    </Dialog>
  );
}

export function CustomersScreen() {
  const navigate = useNavigate();
  const { user, readOnly } = useSession();
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const [data, setData] = useState<{
    results: Customer[];
    total_debt: number;
    total_credit: number;
    overdue_count: number;
  } | null>(null);
  const [adding, setAdding] = useState(false);
  const load = useCallback(() => {
    get<typeof data>(`/api/customers/?filter=${filter}&q=${encodeURIComponent(q)}`)
      .then(setData)
      .catch(() => setData(null));
  }, [filter, q]);
  useEffect(load, [load]);
  return (
    <AppShell
      title={t("cust.title")}
      actions={
        !readOnly && can(user, "customer.create") ? (
          <Button onClick={() => setAdding(true)}>{t("cust.add")}</Button>
        ) : undefined
      }
    >
      {data && (
        <div className="metrics">
          <MetricCard
            label={t("cust.totalDebt")}
            value={<MoneyValue amount={data.total_debt} big />}
            note={t("dash.receivablesNote")}
          />
          <MetricCard
            label={t("cust.totalCredit")}
            value={<MoneyValue amount={data.total_credit} big />}
            note={t("dash.receivablesNote")}
          />
          <MetricCard
            label={t("cust.overdue")}
            value={<span className="ltr">{data.overdue_count}</span>}
            note={t("dash.receivablesNote")}
            tone={data.overdue_count ? "warning" : undefined}
          />
        </div>
      )}
      <div className="row">
        <FilterPills<Filter>
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: t("cust.all") },
            { value: "debt", label: t("cust.withDebt") },
            { value: "overdue", label: t("cust.overdue") },
          ]}
        />
        <input
          className="search"
          placeholder={t("common.search")}
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      <div className="card">
        <DataTable
          empty={t("cust.empty")}
          columns={[
            { key: "name", label: t("cust.name") },
            { key: "phone", label: t("cust.phone") },
            { key: "debt", label: t("cust.debt"), align: "end" },
            { key: "limit", label: t("cust.limit"), align: "end" },
            { key: "status", label: t("cust.status") },
          ]}
          rows={(data?.results ?? []).map((c) => ({
            id: c.id,
            onClick: () => navigate(`/customers/${c.id}`),
            cells: {
              name: c.name,
              phone: <span className="ltr">{c.phone}</span>,
              debt: <MoneyValue amount={c.receivable} />,
              limit: c.credit_allowed ? <MoneyValue amount={c.credit_limit} /> : t("cust.noCredit"),
              status: c.is_overdue ? (
                <StatusBadge tone="danger">{t("cust.overdueBadge")}</StatusBadge>
              ) : (
                <StatusBadge tone="success">{t("cust.ok")}</StatusBadge>
              ),
            },
          }))}
        />
      </div>
      {adding && (
        <CustomerForm
          onClose={() => setAdding(false)}
          onSaved={(c) => {
            setAdding(false);
            navigate(`/customers/${c.id}`);
          }}
        />
      )}
    </AppShell>
  );
}
