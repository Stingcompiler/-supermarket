import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import {
  DataTable,
  Field,
  InlineError,
  MoneyValue,
  QuantityValue,
  SelectField,
  StatusBadge,
} from "../components/ui";
import { dateTime, parseAmount, parseQtyMilli } from "../format";
import { del, get, HttpError, patch, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, useSession } from "../session";
import type { Product } from "../types";

interface Detail extends Product {
  is_active: boolean;
  scale_plu: string | null;
  base_barcodes: string[];
  unit_barcodes: Record<string, string[]>;
  price_history: {
    at: string;
    unit: string | null;
    old: number;
    new: number;
    source: string;
    reason: string;
    by: string;
  }[];
  movements: {
    at: string;
    kind: string;
    qty_milli: number;
    cost_milli?: number;
    sequence: number;
  }[];
}

export function ProductDetailScreen() {
  const { id } = useParams();
  const { user, readOnly } = useSession();
  const edit = !readOnly && can(user, "catalog.manage");
  const [d, setD] = useState<Detail | null>(null);
  const [categories, setCategories] = useState<{ id: string; name_ar: string }[]>([]);
  const [form, setForm] = useState({ name: "", reorder: "", plu: "" });
  const [price, setPrice] = useState({ value: "", reason: "" });
  const [unitForm, setUnitForm] = useState({ name: "", factor: "", price: "", barcode: "" });
  const [barcode, setBarcode] = useState({ code: "", unit: "" });
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    get<Detail>(`/api/products/${id}/`)
      .then((x) => {
        setD(x);
        setForm({
          name: x.name_ar,
          reorder: String(x.reorder_level_milli / 1000),
          plu: x.scale_plu ?? "",
        });
      })
      .catch(() => setD(null));
    get<{ id: string; name_ar: string }[]>("/api/categories/")
      .then(setCategories)
      .catch(() => setCategories([]));
  }, [id]);
  useEffect(load, [load]);

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setError(null);
    setNote(null);
    try {
      await fn();
      if (ok) setNote(ok);
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  if (!d)
    return (
      <AppShell title={t("product.title")}>
        <p>{t("common.loading")}</p>
      </AppShell>
    );

  const saveInfo = () => {
    const reorder = parseQtyMilli(form.reorder || "0");
    if (reorder === null) return setError(t("common.invalidAmount"));
    run(
      () =>
        patch(`/api/products/${d.id}/`, {
          name_ar: form.name,
          reorder_level_milli: reorder,
          scale_plu: form.plu,
        }),
      t("system.saved"),
    );
  };
  const savePrice = () => {
    const value = parseAmount(price.value);
    if (value === null || value < 1) return setError(t("common.invalidAmount"));
    run(async () => {
      await patch(`/api/products/${d.id}/`, { sale_price: value, reason: price.reason });
      setPrice({ value: "", reason: "" });
    }, t("system.saved"));
  };
  const addUnit = () => {
    const factor = parseQtyMilli(unitForm.factor);
    const value = parseAmount(unitForm.price);
    if (!unitForm.name.trim() || factor === null || value === null)
      return setError(t("common.invalidAmount"));
    run(async () => {
      await post(`/api/products/${d.id}/units/`, {
        unit_name: unitForm.name,
        factor_milli: factor,
        sale_price: value,
        barcode: unitForm.barcode,
      });
      setUnitForm({ name: "", factor: "", price: "", barcode: "" });
    });
  };

  return (
    <AppShell title={d.name_ar}>
      {!d.is_active && <Alert tone="warning" title={t("product.archived")} />}
      {note && <Alert tone="success" title={note} />}
      <InlineError message={error} />
      <div className="grid-2">
        <section className="card stack">
          <h2 className="card-title">{t("product.details")}</h2>
          <Field
            label={t("product.name")}
            value={form.name}
            disabled={!edit}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <SelectField
            label={t("product.category")}
            value={d.category_id ?? ""}
            disabled={!edit}
            onChange={(e) =>
              run(() => patch(`/api/products/${d.id}/`, { category_id: e.target.value || null }))
            }
          >
            <option value="">{t("product.noCategory")}</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name_ar}
              </option>
            ))}
          </SelectField>
          <Field
            label={t("product.reorder")}
            className="ltr"
            value={form.reorder}
            disabled={!edit}
            onChange={(e) => setForm({ ...form, reorder: e.target.value })}
          />
          {d.is_weighed && (
            <Field
              label={t("product.scalePlu")}
              className="ltr"
              value={form.plu}
              disabled={!edit}
              onChange={(e) => setForm({ ...form, plu: e.target.value })}
            />
          )}
          <dl className="facts">
            <dt>{t("product.sku")}</dt>
            <dd className="ltr">{d.sku}</dd>
            <dt>{t("product.stock")}</dt>
            <dd>
              <QuantityValue milli={d.stock_milli} unit={d.unit.name_ar} />
            </dd>
            {typeof d.avg_cost_milli === "number" && (
              <>
                <dt>{t("product.cost")}</dt>
                <dd>
                  <MoneyValue amount={Math.round(d.avg_cost_milli / 1000)} />
                </dd>
              </>
            )}
          </dl>
          {edit && (
            <div className="row">
              <Button variant="primary" onClick={saveInfo}>
                {t("common.save")}
              </Button>
              <Button
                variant={d.is_active ? "danger" : "secondary"}
                onClick={() =>
                  run(() => patch(`/api/products/${d.id}/`, { is_active: !d.is_active }))
                }
              >
                {d.is_active ? t("product.archive") : t("product.unarchive")}
              </Button>
            </div>
          )}
        </section>
        <section className="card stack">
          <h2 className="card-title">{t("product.priceChange")}</h2>
          <p>
            {t("product.price")}: <MoneyValue amount={d.sale_price} big /> / {d.unit.name_ar}
          </p>
          {edit && (
            <>
              <Field
                label={t("product.newPrice")}
                className="ltr"
                inputMode="numeric"
                value={price.value}
                onChange={(e) => setPrice({ ...price, value: e.target.value })}
              />
              <Field
                label={t("product.reason")}
                value={price.reason}
                onChange={(e) => setPrice({ ...price, reason: e.target.value })}
              />
              <Button variant="primary" onClick={savePrice} disabled={!price.value}>
                {t("product.priceChange")}
              </Button>
            </>
          )}
        </section>
      </div>
      <section className="card stack">
        <h2 className="card-title">{t("product.units")}</h2>
        <DataTable
          empty="—"
          columns={[
            { key: "name", label: t("product.unitName") },
            { key: "factor", label: t("product.factor"), align: "end" },
            { key: "price", label: t("product.unitPrice"), align: "end" },
            { key: "barcodes", label: t("product.barcodes") },
          ]}
          rows={[
            {
              id: "base",
              cells: {
                name: (
                  <>
                    {d.unit.name_ar} <StatusBadge tone="info">{t("product.baseUnit")}</StatusBadge>
                  </>
                ),
                factor: <span className="ltr">1</span>,
                price: <MoneyValue amount={d.sale_price} />,
                barcodes: (
                  <BarcodeChips
                    codes={d.base_barcodes}
                    edit={edit}
                    onRemove={(c) =>
                      run(() =>
                        del(`/api/products/${d.id}/barcodes/?code=${encodeURIComponent(c)}`),
                      )
                    }
                  />
                ),
              },
            },
            ...d.units.map((u) => ({
              id: u.id,
              cells: {
                name: u.name_ar,
                factor: <QuantityValue milli={u.factor_milli} unit={d.unit.name_ar} />,
                price: <MoneyValue amount={u.sale_price} />,
                barcodes: (
                  <BarcodeChips
                    codes={d.unit_barcodes[u.id] ?? []}
                    edit={edit}
                    onRemove={(c) =>
                      run(() =>
                        del(`/api/products/${d.id}/barcodes/?code=${encodeURIComponent(c)}`),
                      )
                    }
                  />
                ),
              },
            })),
          ]}
        />
        {edit && (
          <>
            <div className="grid-4">
              <Field
                label={t("product.unitName")}
                value={unitForm.name}
                onChange={(e) => setUnitForm({ ...unitForm, name: e.target.value })}
              />
              <Field
                label={t("product.factor")}
                className="ltr"
                value={unitForm.factor}
                onChange={(e) => setUnitForm({ ...unitForm, factor: e.target.value })}
              />
              <Field
                label={t("product.unitPrice")}
                className="ltr"
                inputMode="numeric"
                value={unitForm.price}
                onChange={(e) => setUnitForm({ ...unitForm, price: e.target.value })}
              />
              <Field
                label={t("product.barcode")}
                className="ltr"
                value={unitForm.barcode}
                onChange={(e) => setUnitForm({ ...unitForm, barcode: e.target.value })}
              />
            </div>
            <div className="row-end">
              <Button onClick={addUnit}>{t("product.addUnit")}</Button>
            </div>
            <div className="row">
              <Field
                label={t("product.addBarcode")}
                className="ltr"
                value={barcode.code}
                onChange={(e) => setBarcode({ ...barcode, code: e.target.value })}
              />
              <SelectField
                label={t("product.forUnit")}
                value={barcode.unit}
                onChange={(e) => setBarcode({ ...barcode, unit: e.target.value })}
              >
                <option value="">{d.unit.name_ar}</option>
                {d.units.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name_ar}
                  </option>
                ))}
              </SelectField>
              <Button
                disabled={!barcode.code.trim()}
                onClick={() =>
                  run(async () => {
                    await post(`/api/products/${d.id}/barcodes/`, {
                      code: barcode.code.trim(),
                      product_unit_id: barcode.unit || null,
                    });
                    setBarcode({ code: "", unit: "" });
                  })
                }
              >
                {t("product.addBarcode")}
              </Button>
            </div>
          </>
        )}
      </section>
      <div className="grid-2">
        <section className="card">
          <h2 className="card-title">{t("product.history")}</h2>
          <DataTable
            empty="—"
            columns={[
              { key: "at", label: t("stmt.date") },
              { key: "change", label: t("product.new") },
              { key: "why", label: t("product.reason") },
            ]}
            rows={d.price_history.map((h, i) => ({
              id: String(i),
              cells: {
                at: <span className="ltr">{dateTime(h.at)}</span>,
                change: (
                  <>
                    {h.unit ? `${h.unit}: ` : ""}
                    <span className="ltr">
                      {h.old} → {h.new}
                    </span>
                  </>
                ),
                why: (
                  <>
                    {t(`product.source.${h.source}` as MessageKey)} — {h.by}
                    {h.reason ? ` — ${h.reason}` : ""}
                  </>
                ),
              },
            }))}
          />
        </section>
        <section className="card">
          <h2 className="card-title">{t("product.movements")}</h2>
          <DataTable
            empty="—"
            columns={[
              { key: "at", label: t("stmt.date") },
              { key: "kind", label: t("stmt.type") },
              { key: "qty", label: t("product.stock"), align: "end" },
            ]}
            rows={d.movements.map((m) => ({
              id: String(m.sequence),
              cells: {
                at: <span className="ltr">{dateTime(m.at)}</span>,
                kind: t(`move.${m.kind}` as MessageKey),
                qty: <QuantityValue milli={m.qty_milli} />,
              },
            }))}
          />
        </section>
      </div>
    </AppShell>
  );
}

function BarcodeChips(props: { codes: string[]; edit: boolean; onRemove: (code: string) => void }) {
  return (
    <span className="row">
      {props.codes.map((c) => (
        <span key={c} className="chip ltr">
          {c}
          {props.edit && (
            <button
              type="button"
              aria-label={`${t("product.remove")} ${c}`}
              onClick={() => props.onRemove(c)}
            >
              ×
            </button>
          )}
        </span>
      ))}
    </span>
  );
}
