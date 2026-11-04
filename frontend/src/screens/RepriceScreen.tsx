import { useCallback, useEffect, useState } from "react";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { ProductSearch } from "../components/ProductSearch";
import { AppShell } from "../components/Shell";
import {
  DataTable,
  Dialog,
  Field,
  InlineError,
  MoneyValue,
  SelectField,
  StatusBadge,
} from "../components/ui";
import { dateTime } from "../format";
import { get, HttpError, newKey, post } from "../http";
import { t } from "../i18n";
import type { Product } from "../types";

interface Change {
  product_id: string;
  product_name: string;
  unit_id: string | null;
  unit_name: string;
  old_price: number;
  new_price: number;
}

interface Job {
  id: string;
  status: "applied" | "reversed";
  scope_label: string;
  scope: { all?: boolean; category_id?: string; product_ids?: string[] };
  mode: "percent" | "amount";
  value: number;
  rounding: number;
  changes: number;
  note: string;
  created_by: string;
  created_at: string;
  reversed_by: string | null;
  reversed_at: string | null;
}

/** «10» أو «-5» أو «2.5» → نسبة بالألف (100، −50، 25). */
function percentToPermille(text: string): number | null {
  const m = text
    .trim()
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .match(/^(-?)(\d+)(?:\.(\d))?$/);
  if (!m) return null;
  const v = Number(m[2]) * 10 + Number(m[3] ?? 0);
  return m[1] ? -v : v;
}

export function RepriceScreen() {
  const [categories, setCategories] = useState<{ id: string; name_ar: string }[]>([]);
  const [scope, setScope] = useState("all");
  // «مجموعة» في المواصفة: أصناف يختارها المستخدم (scope.product_ids في الخادم)
  const [picked, setPicked] = useState<Product[]>([]);
  const [mode, setMode] = useState<"percent" | "amount">("percent");
  const [value, setValue] = useState("");
  const [rounding, setRounding] = useState(0);
  const [note, setNote] = useState("");
  const [preview, setPreview] = useState<Change[] | null>(null);
  const [applyKey, setApplyKey] = useState(newKey);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reversing, setReversing] = useState<Job | null>(null);
  const [reverseReason, setReverseReason] = useState("");

  const load = useCallback(() => {
    get<{ id: string; name_ar: string }[]>("/api/categories/")
      .then(setCategories)
      .catch(() => setCategories([]));
    get<Job[]>("/api/reprice/jobs/")
      .then(setJobs)
      .catch(() => setJobs([]));
  }, []);
  useEffect(load, [load]);

  const body = () => {
    const numeric =
      mode === "percent"
        ? percentToPermille(value)
        : /^-?\d+$/.test(value.trim())
          ? Number(value.trim())
          : null;
    if (numeric === null || numeric === 0) return null;
    if (scope === "products" && picked.length === 0) return null;
    return {
      ...(scope === "all"
        ? { all: true }
        : scope === "products"
          ? { product_ids: picked.map((x) => x.id) }
          : { category_id: scope }),
      mode,
      value: numeric,
      rounding,
      note,
    };
  };

  const doPreview = async () => {
    const b = body();
    if (!b) return setError(t("common.invalidAmount"));
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      setPreview((await post<{ changes: Change[] }>("/api/reprice/preview/", b)).changes);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    const b = body();
    if (!b) return;
    setBusy(true);
    setError(null);
    try {
      // مفتاح تكرار واحد للمعاينة الجارية: إعادة الإرسال أو النقر المزدوج لا يضاعف الزيادة
      const job = await post<Job>("/api/reprice/jobs/", b, applyKey);
      setApplyKey(newKey());
      setMessage(`${t("rep.done")} — ${job.changes} ${t("rep.changes")}`);
      setPreview(null);
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const reverse = async () => {
    if (!reversing) return;
    setBusy(true);
    try {
      await post(`/api/reprice/jobs/${reversing.id}/reverse/`, { reason: reverseReason });
      setMessage(t("rep.reversedOk"));
      setReversing(null);
      setReverseReason("");
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const describe = (j: Job) =>
    `${j.mode === "percent" ? `${j.value > 0 ? "+" : ""}${j.value / 10}%` : `${j.value > 0 ? "+" : ""}${j.value}`}${
      j.rounding ? ` · ${t("rep.roundTo")} ${j.rounding}` : ""
    }`;

  return (
    <AppShell title={t("rep.title")}>
      {message && <Alert tone="success" title={message} />}
      <section className="card stack">
        <div className="grid-4">
          <SelectField
            label={t("rep.scope")}
            value={scope}
            onChange={(e) => {
              setScope(e.target.value);
              setPreview(null);
            }}
          >
            <option value="all">{t("rep.all")}</option>
            <option value="products">{t("rep.pickedProducts")}</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {t("rep.category")}: {c.name_ar}
              </option>
            ))}
          </SelectField>
          <SelectField
            label={t("rep.rule")}
            value={mode}
            onChange={(e) => {
              setMode(e.target.value as "percent" | "amount");
              setPreview(null);
            }}
          >
            <option value="percent">{t("rep.percent")}</option>
            <option value="amount">{t("rep.amount")}</option>
          </SelectField>
          <Field
            label={`${t("rep.value")}${mode === "percent" ? " %" : ""}`}
            className="ltr"
            value={value}
            onChange={(e) => {
              setValue(e.target.value);
              setPreview(null);
            }}
          />
          <SelectField
            label={t("rep.rounding")}
            value={rounding}
            onChange={(e) => {
              setRounding(Number(e.target.value));
              setPreview(null);
            }}
          >
            <option value={0}>{t("rep.noRounding")}</option>
            {[10, 50, 100].map((r) => (
              <option key={r} value={r}>
                {t("rep.roundTo")} {r}
              </option>
            ))}
          </SelectField>
        </div>
        <Field label={t("rep.note")} value={note} onChange={(e) => setNote(e.target.value)} />
        <p className="hint">{t("rep.previewHint")}</p>
        <InlineError message={error} />
        {scope === "products" && (
          <div className="stack">
            <ProductSearch
              placeholder={t("rep.pickProduct")}
              onPick={(prod) => {
                setPicked((cur) => (cur.some((x) => x.id === prod.id) ? cur : [...cur, prod]));
                setPreview(null);
              }}
            />
            <div className="kit-grid">
              {picked.length === 0 && <span className="hint">{t("rep.noneChosen")}</span>}
              {picked.map((prod) => (
                <Button
                  key={prod.id}
                  size="sm"
                  variant="secondary"
                  aria-label={`${t("rep.removeProduct")} ${prod.name_ar}`}
                  onClick={() => {
                    setPicked((cur) => cur.filter((x) => x.id !== prod.id));
                    setPreview(null);
                  }}
                >
                  {prod.name_ar} ×
                </Button>
              ))}
            </div>
          </div>
        )}
        <div className="row-end">
          <Button onClick={doPreview} disabled={busy || !value.trim()}>
            {t("rep.preview")}
          </Button>
          {preview && preview.length > 0 && (
            <Button variant="primary" onClick={apply} disabled={busy}>
              {t("rep.apply")} (<span className="ltr">{preview.length}</span>)
            </Button>
          )}
        </div>
      </section>
      {preview && (
        <section className="card">
          <h2 className="card-title">
            <span className="ltr">{preview.length}</span> {t("rep.changes")}
          </h2>
          <DataTable
            empty="—"
            columns={[
              { key: "product", label: t("pur.product") },
              { key: "unit", label: t("rep.unit") },
              { key: "old", label: t("rep.old"), align: "end" },
              { key: "new", label: t("rep.new"), align: "end" },
            ]}
            rows={preview.map((c) => ({
              id: `${c.product_id}-${c.unit_id ?? "base"}`,
              cells: {
                product: c.product_name,
                unit: c.unit_name,
                old: <MoneyValue amount={c.old_price} />,
                new: <MoneyValue amount={c.new_price} />,
              },
            }))}
          />
        </section>
      )}
      <section className="card">
        <h2 className="card-title">{t("rep.jobs")}</h2>
        <DataTable
          empty="—"
          columns={[
            { key: "at", label: t("stmt.date") },
            { key: "rule", label: t("rep.rule") },
            { key: "scope", label: t("rep.scope") },
            { key: "status", label: t("cust.status") },
            { key: "actions", label: "" },
          ]}
          rows={jobs.map((j) => ({
            id: j.id,
            cells: {
              at: <span className="ltr">{dateTime(j.created_at)}</span>,
              rule: (
                <>
                  <span className="ltr">{describe(j)}</span> ·{" "}
                  <span className="ltr">{j.changes}</span> {t("rep.changes")}
                  {j.note ? ` — ${j.note}` : ""}
                </>
              ),
              scope: j.scope.all
                ? t("rep.all")
                : j.scope.product_ids
                  ? `${j.scope_label} ${t("rep.productsCount")}`
                  : j.scope_label,
              status: (
                <StatusBadge tone={j.status === "applied" ? "success" : "neutral"}>
                  {j.status === "applied" ? t("rep.applied") : t("rep.reversed")} —{" "}
                  {j.status === "applied" ? j.created_by : j.reversed_by}
                </StatusBadge>
              ),
              actions:
                j.status === "applied" ? (
                  <Button size="sm" variant="danger" onClick={() => setReversing(j)}>
                    {t("rep.reverse")}
                  </Button>
                ) : null,
            },
          }))}
        />
      </section>
      {reversing && (
        <Dialog
          title={t("rep.reverse")}
          onClose={() => setReversing(null)}
          busy={busy}
          tone="warning"
          footer={
            <Button variant="danger" onClick={reverse} disabled={busy}>
              {t("rep.reverse")}
            </Button>
          }
        >
          <p>{t("rep.reverseConfirm")}</p>
          <p className="ltr">
            {describe(reversing)} · {reversing.changes}
          </p>
          <Field
            label={t("inv.reverseReason")}
            value={reverseReason}
            onChange={(e) => setReverseReason(e.target.value)}
          />
        </Dialog>
      )}
    </AppShell>
  );
}
