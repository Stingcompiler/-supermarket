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
  QuantityValue,
  SelectField,
  StatusBadge,
} from "../components/ui";
import { dateTime, parseQtyMilli, qty } from "../format";
import { del, get, HttpError, post, put } from "../http";
import { t, type MessageKey } from "../i18n";
import type { Product } from "../types";

interface CountLine {
  id: string;
  product: string;
  unit: string;
  system_qty_milli: number;
  counted_qty_milli: number | null;
  diff_milli: number | null;
  reason: string;
}

interface Count {
  id: string;
  status: "draft" | "posted" | "cancelled";
  reference_at: string;
  created_by: string;
  counted: number;
  lines: CountLine[] | null;
}

/** مراجعة الجرد قبل الاعتماد (وثيقة التصميم 9، الصف 9): المعدود، الفروق بأسبابها، وما لم يُعد. */
export function CountReview({ lines }: { lines: CountLine[] }) {
  const counted = lines.filter((l) => l.counted_qty_milli !== null);
  const diffs = counted.filter((l) => (l.diff_milli ?? 0) !== 0);
  const uncounted = lines.length - counted.length;
  return (
    <div className="stack">
      <dl className="facts">
        <dt>{t("inv.reviewCounted")}</dt>
        <dd className="ltr">
          {counted.length} / {lines.length}
        </dd>
        <dt>{t("inv.reviewDiffs")}</dt>
        <dd className="ltr">{diffs.length}</dd>
      </dl>
      {uncounted > 0 && (
        <Alert tone="warning" title={`${t("inv.reviewUncounted")} (${uncounted})`} />
      )}
      {diffs.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t("pur.product")}</th>
                <th data-align="end">{t("inv.system")}</th>
                <th data-align="end">{t("inv.counted")}</th>
                <th data-align="end">{t("inv.diff")}</th>
                <th>{t("inv.reason")}</th>
              </tr>
            </thead>
            <tbody>
              {diffs.map((l) => (
                <tr key={l.id} data-tone={(l.diff_milli ?? 0) < 0 ? "danger" : "warning"}>
                  <td>{l.product}</td>
                  <td data-align="end">
                    <QuantityValue milli={l.system_qty_milli} unit={l.unit} />
                  </td>
                  <td data-align="end">
                    <QuantityValue milli={l.counted_qty_milli ?? 0} />
                  </td>
                  <td data-align="end">
                    <QuantityValue milli={l.diff_milli ?? 0} />
                  </td>
                  <td>{t(`reason.${l.reason}` as MessageKey)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="hint">{t("inv.reviewNoDiffs")}</p>
      )}
    </div>
  );
}

interface Adjustment {
  id: string;
  number: string | null;
  status: string;
  product: string;
  qty_milli: number;
  reason: string;
  note: string;
  created_by: string;
  created_at: string;
}

const REASONS = ["count", "damaged", "expired", "lost", "other"] as const;

export function InventoryScreen() {
  const [counts, setCounts] = useState<Count[]>([]);
  const [open, setOpen] = useState<Count | null>(null);
  const [entries, setEntries] = useState<Record<string, { counted: string; reason: string }>>({});
  const [categories, setCategories] = useState<{ id: string; name_ar: string }[]>([]);
  const [category, setCategory] = useState("");
  const [adjustments, setAdjustments] = useState<Adjustment[]>([]);
  const [adj, setAdj] = useState<{
    product: Product | null;
    qty: string;
    reason: string;
    note: string;
  }>({ product: null, qty: "", reason: "damaged", note: "" });
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmCount, setConfirmCount] = useState(false);
  const [reversing, setReversing] = useState<Adjustment | null>(null);
  const [reverseReason, setReverseReason] = useState("");

  const load = useCallback(() => {
    return get<Count[]>("/api/inventory/counts/")
      .catch(() => [] as Count[])
      .then((list) => {
        setCounts(list);
        const draft = list.find((c) => c.status === "draft");
        if (!draft) {
          setOpen(null);
          return;
        }
        return get<Count>(`/api/inventory/counts/${draft.id}/`).then((full) => {
          setOpen(full);
          setEntries(
            Object.fromEntries(
              (full.lines ?? []).map((l) => [
                l.id,
                {
                  counted:
                    l.counted_qty_milli === null ? "" : qty(l.counted_qty_milli).replace(/,/g, ""),
                  reason: l.reason,
                },
              ]),
            ),
          );
        });
      })
      .finally(() => {
        get<Adjustment[]>("/api/inventory/adjustments/")
          .then(setAdjustments)
          .catch(() => setAdjustments([]));
        get<{ id: string; name_ar: string }[]>("/api/categories/")
          .then(setCategories)
          .catch(() => setCategories([]));
      });
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const run = async (fn: () => Promise<unknown>, ok?: string, keepNote = false) => {
    setError(null);
    if (!keepNote) setNote(null);
    try {
      await fn();
      if (ok) setNote(ok);
      await load();
      return true;
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
      return false;
    }
  };

  /** يحفظ المعدود؛ ومع `thenReview` يفتح مراجعة الفروق على ما حُفظ فعلاً في الخادم. */
  const saveCounts = async (thenReview = false) => {
    if (!open?.lines) return;
    const lines: { id: string; counted_qty_milli: number | null; reason: string }[] = [];
    for (const l of open.lines) {
      const e = entries[l.id];
      if (!e) continue;
      const value = e.counted.trim() === "" ? null : parseQtyMilli(e.counted);
      if (e.counted.trim() !== "" && value === null)
        return setError(`${l.product}: ${t("common.invalidAmount")}`);
      lines.push({ id: l.id, counted_qty_milli: value, reason: e.reason });
    }
    const ok = await run(
      () => put(`/api/inventory/counts/${open.id}/`, { lines }),
      thenReview ? undefined : t("system.saved"),
    );
    if (ok && thenReview) setConfirmCount(true);
  };

  const addAdjustment = () => {
    const value = parseQtyMilli(adj.qty.replace(/^-/, ""));
    if (!adj.product || value === null || value === 0) return setError(t("common.invalidAmount"));
    const signed = adj.qty.trim().startsWith("-") ? -value : value;
    run(async () => {
      await post("/api/inventory/adjustments/", {
        product_id: adj.product!.id,
        qty_milli: signed,
        reason: adj.reason,
        note: adj.note,
      });
      setAdj({ product: null, qty: "", reason: "damaged", note: "" });
    });
  };

  return (
    <AppShell title={t("inv.title")}>
      {note && <Alert tone="success" title={note} />}
      <InlineError message={error} />
      <section className="card stack">
        <h2 className="card-title">{open ? t("inv.open") : t("inv.counts")}</h2>
        {!open && (
          <div className="row">
            <Button variant="primary" onClick={() => run(() => post("/api/inventory/counts/", {}))}>
              {t("inv.startAll")}
            </Button>
            <SelectField
              label={t("product.category")}
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              <option value="">—</option>
              {categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name_ar}
                </option>
              ))}
            </SelectField>
            <Button
              disabled={!category}
              onClick={() => run(() => post("/api/inventory/counts/", { category_id: category }))}
            >
              {t("inv.startCategory")}
            </Button>
          </div>
        )}
        {open?.lines && (
          <>
            <p className="hint">{t("inv.countHint")}</p>
            <p>
              <span className="ltr">{dateTime(open.reference_at)}</span> · {open.created_by} ·{" "}
              {t("inv.progress")}{" "}
              <span className="ltr">
                {open.lines.filter((l) => (entries[l.id]?.counted ?? "") !== "").length}
              </span>{" "}
              {t("inv.of")} <span className="ltr">{open.lines.length}</span>
            </p>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>{t("pur.product")}</th>
                    <th data-align="end">{t("inv.system")}</th>
                    <th>{t("inv.counted")}</th>
                    <th data-align="end">{t("inv.diff")}</th>
                    <th>{t("inv.reason")}</th>
                  </tr>
                </thead>
                <tbody>
                  {open.lines.map((l) => {
                    const e = entries[l.id] ?? { counted: "", reason: "count" };
                    const counted = e.counted.trim() === "" ? null : parseQtyMilli(e.counted);
                    const diff = counted === null ? null : counted - l.system_qty_milli;
                    return (
                      <tr
                        key={l.id}
                        data-tone={diff !== null && diff !== 0 ? "warning" : undefined}
                      >
                        <td>{l.product}</td>
                        <td data-align="end">
                          <QuantityValue milli={l.system_qty_milli} unit={l.unit} />
                        </td>
                        <td>
                          <input
                            className="cell-input ltr"
                            aria-label={`${t("inv.counted")} ${l.product}`}
                            value={e.counted}
                            onChange={(ev) =>
                              setEntries({ ...entries, [l.id]: { ...e, counted: ev.target.value } })
                            }
                          />
                        </td>
                        <td data-align="end">
                          {diff === null ? "—" : <QuantityValue milli={diff} />}
                        </td>
                        <td>
                          <select
                            aria-label={`${t("inv.reason")} ${l.product}`}
                            value={e.reason}
                            onChange={(ev) =>
                              setEntries({ ...entries, [l.id]: { ...e, reason: ev.target.value } })
                            }
                          >
                            {REASONS.filter((r) => r !== "other").map((r) => (
                              <option key={r} value={r}>
                                {t(`reason.${r}` as MessageKey)}
                              </option>
                            ))}
                          </select>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="row-end">
              <Button
                variant="danger"
                onClick={() => run(() => del(`/api/inventory/counts/${open.id}/`))}
              >
                {t("inv.cancel")}
              </Button>
              <Button onClick={() => void saveCounts()}>{t("inv.saveCounts")}</Button>
              <Button variant="primary" onClick={() => void saveCounts(true)}>
                {t("inv.reviewCount")}
              </Button>
            </div>
          </>
        )}
        {confirmCount && open && (
          <Dialog
            title={t("inv.postCount")}
            onClose={() => setConfirmCount(false)}
            footer={
              <>
                <Button onClick={() => setConfirmCount(false)}>{t("common.cancel")}</Button>
                <Button
                  variant="primary"
                  onClick={() =>
                    run(
                      async () => {
                        const r = await post<{ result: { adjustments: unknown[] } }>(
                          `/api/inventory/counts/${open.id}/post/`,
                          {},
                          `cnt-${open.id}`,
                        );
                        setConfirmCount(false);
                        setNote(
                          `${t("inv.countPosted")} — ${t("inv.adjustmentsCreated")}: ${r.result.adjustments.length}`,
                        );
                      },
                      undefined,
                      true,
                    )
                  }
                >
                  {t("common.confirm")}
                </Button>
              </>
            }
          >
            <CountReview lines={open.lines ?? []} />
            <p>{t("inv.postCountConfirm")}</p>
          </Dialog>
        )}
        {!open && (
          <DataTable
            empty={t("inv.noOpen")}
            columns={[
              { key: "at", label: t("stmt.date") },
              { key: "by", label: t("backup.by") },
              { key: "status", label: t("cust.status") },
            ]}
            rows={counts.map((c) => ({
              id: c.id,
              cells: {
                at: <span className="ltr">{dateTime(c.reference_at)}</span>,
                by: c.created_by,
                status: (
                  <StatusBadge tone={c.status === "posted" ? "success" : "neutral"}>
                    {t(`inv.${c.status}` as MessageKey)}
                  </StatusBadge>
                ),
              },
            }))}
          />
        )}
      </section>
      <section className="card stack">
        <h2 className="card-title">{t("inv.adjustments")}</h2>
        <div className="grid-4">
          <div className="field">
            <span className="field-label">{t("pur.product")}</span>
            {adj.product ? (
              <span className="row">
                <strong>{adj.product.name_ar}</strong>
                <Button size="sm" variant="text" onClick={() => setAdj({ ...adj, product: null })}>
                  ×
                </Button>
              </span>
            ) : (
              <ProductSearch
                placeholder={t("pur.search")}
                onPick={(p) => setAdj({ ...adj, product: p })}
              />
            )}
          </div>
          <Field
            label={t("inv.qtyChange")}
            className="ltr"
            value={adj.qty}
            onChange={(e) => setAdj({ ...adj, qty: e.target.value })}
          />
          <SelectField
            label={t("inv.reason")}
            value={adj.reason}
            onChange={(e) => setAdj({ ...adj, reason: e.target.value })}
          >
            {REASONS.filter((r) => r !== "count").map((r) => (
              <option key={r} value={r}>
                {t(`reason.${r}` as MessageKey)}
              </option>
            ))}
          </SelectField>
          <Field
            label={t("pur.note")}
            value={adj.note}
            onChange={(e) => setAdj({ ...adj, note: e.target.value })}
          />
        </div>
        <div className="row-end">
          <Button onClick={addAdjustment} disabled={!adj.product || !adj.qty}>
            {t("inv.newAdjustment")}
          </Button>
        </div>
        <DataTable
          empty="—"
          columns={[
            { key: "at", label: t("stmt.date") },
            { key: "product", label: t("pur.product") },
            { key: "qty", label: t("pur.qty"), align: "end" },
            { key: "reason", label: t("inv.reason") },
            { key: "actions", label: "" },
          ]}
          rows={adjustments.map((a) => ({
            id: a.id,
            cells: {
              at: <span className="ltr">{dateTime(a.created_at)}</span>,
              product: a.product,
              qty: <QuantityValue milli={a.qty_milli} />,
              reason: (
                <>
                  {t(`reason.${a.reason}` as MessageKey)}
                  {a.note ? ` — ${a.note}` : ""}{" "}
                  <StatusBadge
                    tone={
                      a.status === "posted"
                        ? "success"
                        : a.status === "draft"
                          ? "warning"
                          : "neutral"
                    }
                  >
                    {a.number ? <span className="ltr">{a.number} </span> : null}
                    {t(`inv.status.${a.status}` as MessageKey)}
                  </StatusBadge>
                </>
              ),
              actions:
                a.status === "draft" ? (
                  <span className="row">
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() =>
                        run(() =>
                          post(`/api/inventory/adjustments/${a.id}/post/`, {}, `adj-${a.id}`),
                        )
                      }
                    >
                      {t("inv.post")}
                    </Button>
                    <Button
                      size="sm"
                      variant="text"
                      onClick={() => run(() => del(`/api/inventory/adjustments/${a.id}/`))}
                    >
                      {t("pur.remove")}
                    </Button>
                  </span>
                ) : a.status === "posted" ? (
                  <Button size="sm" variant="danger" onClick={() => setReversing(a)}>
                    {t("inv.reverse")}
                  </Button>
                ) : null,
            },
          }))}
        />
      </section>
      {reversing && (
        <Dialog
          title={`${t("inv.reverse")} ${reversing.number ?? ""}`}
          onClose={() => setReversing(null)}
          footer={
            <Button
              variant="danger"
              disabled={!reverseReason.trim()}
              onClick={() =>
                run(async () => {
                  await post(
                    `/api/inventory/adjustments/${reversing.id}/reverse/`,
                    { reason: reverseReason },
                    `adjr-${reversing.id}`,
                  );
                  setReversing(null);
                  setReverseReason("");
                })
              }
            >
              {t("inv.reverse")}
            </Button>
          }
        >
          <p>
            {reversing.product} — <QuantityValue milli={reversing.qty_milli} />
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
