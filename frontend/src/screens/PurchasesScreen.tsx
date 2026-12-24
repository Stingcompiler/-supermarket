import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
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
import { dateOnly, money, parseAmount, parseQtyMilli, qty } from "../format";
import { del, get, HttpError, patch, post, put } from "../http";
import { t, type MessageKey } from "../i18n";
import type { Product } from "../types";

interface Supplier {
  id: string;
  name: string;
  phone: string;
  payable: number;
}

interface PurchaseRow {
  id: string;
  number: string | null;
  status: "draft" | "posted" | "reversed";
  supplier: Supplier;
  supplier_ref: string;
  invoice_date: string;
  total: number;
  created_by: string;
}

interface EditLine {
  key: string;
  product: Pick<Product, "id" | "name_ar" | "unit" | "units" | "is_weighed">;
  unitId: string;
  qty: string;
  cost: string;
}

const statusTone = (s: string) =>
  s === "posted" ? "success" : s === "draft" ? "warning" : "neutral";

export function PurchasesScreen() {
  const navigate = useNavigate();
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [rows, setRows] = useState<PurchaseRow[]>([]);
  const [adding, setAdding] = useState(false);
  const load = useCallback(() => {
    get<Supplier[]>("/api/suppliers/")
      .then(setSuppliers)
      .catch(() => setSuppliers([]));
    get<PurchaseRow[]>("/api/purchases/")
      .then(setRows)
      .catch(() => setRows([]));
  }, []);
  useEffect(load, [load]);
  return (
    <AppShell
      title={t("nav.purchases")}
      actions={
        <>
          <Button onClick={() => setAdding(true)}>{t("sup.add")}</Button>
          <Button
            variant="primary"
            onClick={() => navigate("/purchases/new")}
            disabled={!suppliers.length}
          >
            {t("pur.new")}
          </Button>
        </>
      }
    >
      <div className="grid-2">
        <section className="card">
          <h2 className="card-title">{t("sup.title")}</h2>
          <DataTable
            empty={t("sup.empty")}
            columns={[
              { key: "name", label: t("sup.name") },
              { key: "phone", label: t("sup.phone") },
              { key: "payable", label: t("sup.payable"), align: "end" },
            ]}
            rows={suppliers.map((s) => ({
              id: s.id,
              onClick: () => navigate(`/suppliers/${s.id}`),
              cells: {
                name: s.name,
                phone: <span className="ltr">{s.phone}</span>,
                payable: <MoneyValue amount={s.payable} />,
              },
            }))}
          />
        </section>
        <section className="card">
          <h2 className="card-title">{t("pur.title")}</h2>
          <DataTable
            empty={t("pur.empty")}
            columns={[
              { key: "date", label: t("pur.date") },
              { key: "supplier", label: t("pur.supplier") },
              { key: "status", label: t("cust.status") },
              { key: "total", label: t("pur.lineTotal"), align: "end" },
            ]}
            rows={rows.map((r) => ({
              id: r.id,
              onClick: () => navigate(`/purchases/${r.id}`),
              cells: {
                date: <span className="ltr">{dateOnly(r.invoice_date)}</span>,
                supplier: `${r.supplier.name}${r.supplier_ref ? ` — ${r.supplier_ref}` : ""}`,
                status: (
                  <StatusBadge tone={statusTone(r.status)}>
                    {r.number ? <span className="ltr">{r.number} </span> : null}
                    {t(`pur.${r.status}` as MessageKey)}
                  </StatusBadge>
                ),
                total: <MoneyValue amount={r.total} />,
              },
            }))}
          />
        </section>
      </div>
      {adding && (
        <SupplierForm
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            load();
          }}
        />
      )}
    </AppShell>
  );
}

export function SupplierForm({
  supplier,
  onClose,
  onSaved,
}: {
  supplier?: { id: string; name: string; phone: string };
  onClose: () => void;
  onSaved: () => void;
}) {
  const [f, setF] = useState({ name: supplier?.name ?? "", phone: supplier?.phone ?? "" });
  const [error, setError] = useState<string | null>(null);
  return (
    <Dialog
      title={supplier ? t("sup.edit") : t("sup.add")}
      onClose={onClose}
      footer={
        <Button
          variant="primary"
          onClick={async () => {
            try {
              if (supplier) await patch(`/api/suppliers/${supplier.id}/`, f);
              else await post("/api/suppliers/", f);
              onSaved();
            } catch (err) {
              setError(err instanceof HttpError ? err.message : String(err));
            }
          }}
        >
          {t("common.save")}
        </Button>
      }
    >
      <Field
        label={t("sup.name")}
        value={f.name}
        onChange={(e) => setF({ ...f, name: e.target.value })}
      />
      <Field
        label={t("sup.phone")}
        className="ltr"
        value={f.phone}
        onChange={(e) => setF({ ...f, phone: e.target.value })}
      />
      <InlineError message={error} />
    </Dialog>
  );
}

export function PurchaseEditor() {
  const { id } = useParams();
  const navigate = useNavigate();
  const isNew = id === "new";
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [status, setStatus] = useState<string>("draft");
  const [number, setNumber] = useState<string | null>(null);
  const [head, setHead] = useState({
    supplier_id: "",
    supplier_ref: "",
    invoice_date: new Date().toISOString().slice(0, 10),
    note: "",
  });
  const [lines, setLines] = useState<EditLine[]>([]);
  const [serverTotal, setServerTotal] = useState<number | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string>("");
  const [reload, setReload] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const [posting, setPosting] = useState(false);
  const [returning, setReturning] = useState(false);
  const postKey = useRef<string | null>(null);

  useEffect(() => {
    get<Supplier[]>("/api/suppliers/").then((s) => {
      setSuppliers(s);
      if (isNew && s.length) setHead((h) => ({ ...h, supplier_id: h.supplier_id || s[0].id }));
    });
    if (!isNew) {
      get<{
        status: string;
        number: string | null;
        supplier: Supplier;
        supplier_ref: string;
        invoice_date: string;
        note: string;
        total: number;
        lines: {
          id: string;
          product_id: string;
          product: string;
          product_unit_id: string | null;
          unit: string;
          qty_milli: number;
          unit_cost: number;
        }[];
      }>(`/api/purchases/${id}/`).then(async (p) => {
        setStatus(p.status);
        setNumber(p.number);
        setServerTotal(p.total);
        setHead({
          supplier_id: p.supplier.id,
          supplier_ref: p.supplier_ref,
          invoice_date: p.invoice_date,
          note: p.note,
        });
        const products = await Promise.all(
          p.lines.map((l) => get<Product>(`/api/products/${l.product_id}/`)),
        );
        setLines(
          p.lines.map((l, i) => ({
            key: l.id,
            product: products[i],
            unitId: l.product_unit_id ?? "",
            qty: qty(l.qty_milli).replace(/,/g, ""),
            cost: String(l.unit_cost),
          })),
        );
        setSaved(
          snapshot(
            {
              supplier_id: p.supplier.id,
              supplier_ref: p.supplier_ref,
              invoice_date: p.invoice_date,
              note: p.note,
            },
            p.lines.map((l) => ({
              product_id: l.product_id,
              unitId: l.product_unit_id ?? "",
              qty: qty(l.qty_milli).replace(/,/g, ""),
              cost: String(l.unit_cost),
            })),
          ),
        );
      });
    }
  }, [id, isNew, reload]);

  const dirty =
    snapshot(
      head,
      lines.map((l) => ({ product_id: l.product.id, unitId: l.unitId, qty: l.qty, cost: l.cost })),
    ) !== saved;

  const postPurchase = async () => {
    if (!postKey.current) postKey.current = crypto.randomUUID();
    setPosting(true);
    setError(null);
    try {
      await post(`/api/purchases/${id}/post/`, {}, postKey.current, 30000);
      postKey.current = null;
      setConfirming(false);
      setNote(t("pur.posted.ok"));
      setReload((n) => n + 1);
    } catch (err) {
      if (err instanceof HttpError && err.status !== null) postKey.current = null;
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setPosting(false);
    }
  };

  const editable = status === "draft";
  const lineTotal = (l: EditLine) => {
    const q = parseQtyMilli(l.qty);
    const c = parseAmount(l.cost);
    return q === null || c === null ? null : Math.floor((q * c + 500) / 1000);
  };
  const shownTotal = lines.reduce((s, l) => s + (lineTotal(l) ?? 0), 0);

  const save = async () => {
    setError(null);
    setNote(null);
    const payloadLines = [];
    for (const l of lines) {
      const q = parseQtyMilli(l.qty);
      const c = parseAmount(l.cost);
      if (q === null || c === null)
        return setError(`${l.product.name_ar}: ${t("common.invalidAmount")}`);
      payloadLines.push({
        product_id: l.product.id,
        product_unit_id: l.unitId || null,
        qty_milli: q,
        unit_cost: c,
      });
    }
    try {
      const body = { ...head, lines: payloadLines };
      const r = isNew
        ? await post<{ id: string; total: number }>("/api/purchases/", body)
        : await put<{ id: string; total: number }>(`/api/purchases/${id}/`, body);
      setServerTotal(r.total);
      setNote(t("pur.saved"));
      if (isNew) navigate(`/purchases/${r.id}`, { replace: true });
      else setReload((n) => n + 1);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  return (
    <AppShell
      title={
        number
          ? `${t("pur.title")} ${number}`
          : isNew
            ? t("pur.new")
            : `${t("pur.draft")} — ${head.supplier_ref || t("pur.title")}`
      }
    >
      {editable && <Alert tone="warning" title={t("pur.draftNote")} />}
      {note && <Alert tone="success" title={note} />}
      <section className="card stack">
        <div className="grid-4">
          <SelectField
            label={t("pur.supplier")}
            value={head.supplier_id}
            disabled={!editable || !isNew}
            onChange={(e) => setHead({ ...head, supplier_id: e.target.value })}
          >
            {suppliers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </SelectField>
          <Field
            label={t("pur.ref")}
            className="ltr"
            value={head.supplier_ref}
            disabled={!editable}
            onChange={(e) => setHead({ ...head, supplier_ref: e.target.value })}
          />
          <Field
            label={t("pur.date")}
            type="date"
            className="ltr"
            value={head.invoice_date}
            disabled={!editable}
            onChange={(e) => setHead({ ...head, invoice_date: e.target.value })}
          />
          <Field
            label={t("pur.note")}
            value={head.note}
            disabled={!editable}
            onChange={(e) => setHead({ ...head, note: e.target.value })}
          />
        </div>
      </section>
      <section className="card stack">
        <h2 className="card-title">{t("pur.lines")}</h2>
        {editable && (
          <ProductSearch
            placeholder={t("pur.search")}
            onPick={(p) =>
              setLines([
                ...lines,
                { key: crypto.randomUUID(), product: p, unitId: "", qty: "1", cost: "" },
              ])
            }
          />
        )}
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t("pur.product")}</th>
                <th>{t("pur.unit")}</th>
                <th>{t("pur.qty")}</th>
                <th>{t("pur.cost")}</th>
                <th data-align="end">{t("pur.lineTotal")}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {lines.map((l) => {
                const total = lineTotal(l);
                const update = (patch: Partial<EditLine>) =>
                  setLines(lines.map((x) => (x.key === l.key ? { ...x, ...patch } : x)));
                return (
                  <tr key={l.key}>
                    <td>{l.product.name_ar}</td>
                    <td>
                      <select
                        aria-label={t("pur.unit")}
                        value={l.unitId}
                        disabled={!editable}
                        onChange={(e) => update({ unitId: e.target.value })}
                      >
                        <option value="">{l.product.unit.name_ar}</option>
                        {l.product.units.map((u) => (
                          <option key={u.id} value={u.id}>
                            {u.name_ar} ({qty(u.factor_milli)})
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <input
                        className="cell-input ltr"
                        aria-label={t("pur.qty")}
                        value={l.qty}
                        disabled={!editable}
                        onChange={(e) => update({ qty: e.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        className="cell-input ltr"
                        aria-label={t("pur.cost")}
                        inputMode="numeric"
                        value={l.cost}
                        disabled={!editable}
                        onChange={(e) => update({ cost: e.target.value })}
                      />
                    </td>
                    <td data-align="end">{total === null ? "—" : <MoneyValue amount={total} />}</td>
                    <td>
                      {editable && (
                        <Button
                          size="sm"
                          variant="text"
                          aria-label={t("pur.remove")}
                          onClick={() => setLines(lines.filter((x) => x.key !== l.key))}
                        >
                          ×
                        </Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p>
          {t("pur.total")}:{" "}
          <MoneyValue amount={serverTotal !== null && !editable ? serverTotal : shownTotal} big />
          {serverTotal !== null && editable && serverTotal !== shownTotal && (
            <span className="hint">
              {" "}
              ({t("pur.savedTotal")} <span className="ltr">{money(serverTotal)}</span>)
            </span>
          )}
        </p>
        <InlineError message={error} />
        {editable && (
          <div className="row-end">
            {!isNew && (
              <Button
                variant="danger"
                onClick={async () => {
                  await del(`/api/purchases/${id}/`);
                  navigate("/purchases");
                }}
              >
                {t("pur.deleteDraft")}
              </Button>
            )}
            <Button onClick={save} disabled={!lines.length || !head.supplier_id}>
              {t("pur.saveDraft")}
            </Button>
            {!isNew && (
              <Button
                variant="primary"
                onClick={() => setConfirming(true)}
                disabled={dirty || !lines.length}
                title={dirty ? t("pur.unsaved") : undefined}
              >
                {t("pur.post")}
              </Button>
            )}
          </div>
        )}
        {editable && !isNew && dirty && <p className="hint">{t("pur.unsaved")}</p>}
      </section>
      {status === "posted" && id && (
        <PurchaseReturns purchaseId={id} lines={lines} open={returning} onOpen={setReturning} />
      )}
      {confirming && (
        <Dialog
          title={t("pur.post")}
          onClose={() => setConfirming(false)}
          busy={posting}
          footer={
            <>
              <Button onClick={() => setConfirming(false)} disabled={posting}>
                {t("common.cancel")}
              </Button>
              <Button variant="primary" onClick={postPurchase} disabled={posting}>
                {t("common.confirm")}
              </Button>
            </>
          }
        >
          <p>{t("pur.postConfirm")}</p>
          <p>
            {t("pur.total")}: <MoneyValue amount={serverTotal ?? shownTotal} big />
          </p>
          <InlineError message={error} />
        </Dialog>
      )}
    </AppShell>
  );
}

function snapshot(
  head: { supplier_id: string; supplier_ref: string; invoice_date: string; note: string },
  lines: { product_id: string; unitId: string; qty: string; cost: string }[],
): string {
  return JSON.stringify([head.supplier_id, head.supplier_ref, head.invoice_date, head.note, lines]);
}

interface ReturnLineInfo {
  id: string;
  unit_factor_milli: number;
  base_qty_milli: number;
  returned_base_milli: number;
}

interface ReturnRow {
  id: string;
  number: string | null;
  status: string;
  reason: string;
  total: number;
  created_at: string;
}

function PurchaseReturns(props: {
  purchaseId: string;
  lines: EditLine[];
  open: boolean;
  onOpen: (v: boolean) => void;
}) {
  const [returns, setReturns] = useState<ReturnRow[]>([]);
  const [lineInfo, setLineInfo] = useState<ReturnLineInfo[]>([]);
  const [qtys, setQtys] = useState<Record<string, string>>({});
  // «كل الباقي»: يُرسل الباقي بالوحدة الأساسية كما هو، فتُرد غرامات التقريب الباقية من موزون معامله
  // ليس من مضاعفات 1000 (3-U2، قرار المالك 3-AB1: الغرامات بضاعة تبقى على المورد حتى تُرد)
  const [rest, setRest] = useState<Record<number, boolean>>({});
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    get<ReturnRow[]>(`/api/purchases/${props.purchaseId}/returns/`)
      .then(setReturns)
      .catch(() => setReturns([]));
    get<{ lines: ReturnLineInfo[] }>(`/api/purchases/${props.purchaseId}/`)
      .then((p) => setLineInfo(p.lines))
      .catch(() => setLineInfo([]));
  }, [props.purchaseId]);
  useEffect(load, [load]);

  const postReturn = async (returnId: string) => {
    await post(`/api/purchase-returns/${returnId}/post/`, {}, `prt-${returnId}`, 30000);
    setPending(null);
    props.onOpen(false);
    load();
  };

  const submit = async () => {
    setError(null);
    const lines = [];
    for (let i = 0; i < props.lines.length; i++) {
      const info = lineInfo[i];
      if (rest[i] && info) {
        lines.push({ purchase_line_id: info.id, base_qty_milli: remainingBase(info) });
        continue;
      }
      const value = (qtys[i] ?? "").trim();
      if (!value) continue;
      const milli = parseQtyMilli(value);
      if (milli === null || milli === 0) return setError(t("common.invalidAmount"));
      lines.push(
        info && byPack(props.lines[i], info)
          ? { purchase_line_id: info.id, base_qty_milli: milli }
          : { purchase_line_id: info?.id, qty_milli: milli },
      );
    }
    if (!lines.length || !reason.trim()) return setError(t("common.required"));
    setBusy(true);
    let created: string | null = null;
    try {
      created = (
        await post<{ id: string }>("/api/purchase-returns/", {
          purchase_id: props.purchaseId,
          reason,
          lines,
        })
      ).id;
      await postReturn(created);
      setQtys({});
      setRest({});
      setReason("");
    } catch (err) {
      if (created) setPending(created);
      setError(err instanceof HttpError ? err.message : String(err));
      load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card stack">
      <div className="row">
        <h2 className="card-title">{t("pur.returns")}</h2>
        <Button onClick={() => props.onOpen(true)}>{t("pur.return")}</Button>
      </div>
      <DataTable
        empty="—"
        columns={[
          { key: "at", label: t("stmt.date") },
          { key: "reason", label: t("pur.returnReason") },
          { key: "status", label: t("cust.status") },
          { key: "total", label: t("pur.lineTotal"), align: "end" },
        ]}
        rows={returns.map((r) => ({
          id: r.id,
          cells: {
            at: <span className="ltr">{dateOnly(r.created_at)}</span>,
            reason: r.reason,
            status: (
              <StatusBadge tone={statusTone(r.status)}>
                {r.number ? <span className="ltr">{r.number} </span> : null}
                {t(`pur.${r.status}` as MessageKey)}
              </StatusBadge>
            ),
            total: <MoneyValue amount={r.total} />,
          },
        }))}
      />
      {props.open && (
        <Dialog
          title={t("pur.return")}
          onClose={() => props.onOpen(false)}
          busy={busy}
          wide
          footer={
            pending ? (
              <>
                <Button
                  variant="danger"
                  onClick={async () => {
                    await del(`/api/purchase-returns/${pending}/`);
                    setPending(null);
                    load();
                  }}
                >
                  {t("pur.returnDelete")}
                </Button>
                <Button
                  variant="primary"
                  onClick={async () => {
                    try {
                      await postReturn(pending);
                    } catch (err) {
                      setError(err instanceof HttpError ? err.message : String(err));
                    }
                  }}
                >
                  {t("pur.returnPostAgain")}
                </Button>
              </>
            ) : (
              <Button variant="primary" onClick={submit} disabled={busy}>
                {t("pur.returnPost")}
              </Button>
            )
          }
        >
          {pending && <Alert tone="warning" title={t("pur.returnDraftLeft")} />}
          {props.lines.map((l, i) => {
            const info = lineInfo[i];
            const left = info ? remainingBase(info) : 0;
            const packs = !!info && byPack(l, info);
            // للعرض: الباقي بالعبوات لبند الكرتونة، وبوحدة الشراء (مقرَّباً لأسفل) لغيره
            const shownLeft = info
              ? packs
                ? left
                : Math.floor((left * 1000) / info.unit_factor_milli)
              : 0;
            return (
              <div key={l.key} className="row">
                <span className="grow">
                  {l.product.name_ar} — <span className="ltr">{l.qty}</span>
                </span>
                <input
                  className="cell-input ltr"
                  aria-label={`${t("pur.returnQty")} ${l.product.name_ar}`}
                  title={packs ? `${t("ret.inUnit")} ${l.product.unit.name_ar}` : undefined}
                  placeholder={info ? qty(shownLeft) : undefined}
                  value={qtys[i] ?? ""}
                  onChange={(e) => {
                    setQtys({ ...qtys, [i]: e.target.value });
                    setRest({ ...rest, [i]: false });
                  }}
                />
                <Button
                  size="sm"
                  aria-pressed={!!rest[i]}
                  aria-label={`${t("pur.returnRest")} ${l.product.name_ar}`}
                  disabled={left <= 0}
                  onClick={() => {
                    setQtys({ ...qtys, [i]: qty(shownLeft) });
                    setRest({ ...rest, [i]: true });
                  }}
                >
                  {t("pur.returnRest")}
                </Button>
                {packs && <span className="hint">{l.product.unit.name_ar}</span>}
              </div>
            );
          })}
          <Field
            label={t("pur.returnReason")}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <InlineError message={error} />
        </Dialog>
      )}
    </section>
  );
}

/** بند كرتونة من صنف غير موزون (معامل غير 1000): يُدخل المرتجع بالعبوات (الوحدة الأساسية) ليمكن رد
 * بعضها، كما في مرتجع البيع (3-U2). الموزون يبقى بوحدة الشراء، و«كل الباقي» يرد غراماته الباقية. */
function byPack(line: EditLine, info: ReturnLineInfo): boolean {
  return !line.product.is_weighed && info.unit_factor_milli !== 1000;
}

/** ما بقي من بند الشراء بالوحدة الأساسية: كله لا بوحدة الشراء المقرَّبة لأسفل. */
function remainingBase(info: ReturnLineInfo): number {
  return Math.max(info.base_qty_milli - info.returned_base_milli, 0);
}
