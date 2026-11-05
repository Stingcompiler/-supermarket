import { useState } from "react";
import { Button } from "../components/Button";
import { Dialog, Field, InlineError } from "../components/ui";
import { parseAmount, parseQtyMilli } from "../format";
import { HttpError, newKey, post } from "../http";
import { t } from "../i18n";
import { can, useSession } from "../session";
import type { Product } from "../types";

export function ProductForm({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved: (p: Product) => void;
}) {
  const { user } = useSession();
  // الرصيد الافتتاحي يضع تكلفة المخزون: من صلاحية المشتريات والتكلفة (D-121)
  const canOpening = can(user, "purchase.manage");
  const [f, setF] = useState({
    name: "",
    sku: "",
    unit: t("product.defaultUnit"),
    price: "",
    weighed: false,
    barcode: "",
    qty: "0",
    cost: "0",
    reorder: "0",
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [key] = useState(newKey);

  const submit = async () => {
    const price = parseAmount(f.price);
    const qtyMilli = parseQtyMilli(f.qty);
    const costPound = parseAmount(f.cost);
    const reorder = parseQtyMilli(f.reorder);
    if (!f.name.trim() || !f.sku.trim()) return setError(t("common.required"));
    if (price === null || price < 1 || costPound === null || qtyMilli === null || reorder === null)
      return setError(t("common.invalidAmount"));
    setBusy(true);
    setError(null);
    try {
      const p = await post<Product>(
        "/api/products/",
        {
          name_ar: f.name.trim(),
          sku: f.sku.trim(),
          unit_name: f.unit.trim(),
          sale_price: price,
          is_weighed: f.weighed,
          barcode: f.barcode.trim(),
          opening_qty_milli: canOpening ? qtyMilli : 0,
          opening_cost_milli: canOpening ? costPound * 1000 : 0,
          reorder_level_milli: reorder,
        },
        key,
      );
      onSaved(p);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={t("product.add")}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button variant="primary" onClick={submit} disabled={busy}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="grid-2">
        <Field
          label={t("product.name")}
          value={f.name}
          onChange={(e) => setF({ ...f, name: e.target.value })}
        />
        <Field
          label={t("product.sku")}
          className="ltr"
          value={f.sku}
          onChange={(e) => setF({ ...f, sku: e.target.value })}
        />
        <Field
          label={t("product.unit")}
          value={f.unit}
          onChange={(e) => setF({ ...f, unit: e.target.value })}
        />
        <Field
          label={t("product.price")}
          className="ltr"
          inputMode="numeric"
          value={f.price}
          onChange={(e) => setF({ ...f, price: e.target.value })}
        />
        <Field
          label={t("product.barcode")}
          className="ltr"
          value={f.barcode}
          onChange={(e) => setF({ ...f, barcode: e.target.value })}
        />
        <Field
          label={t("product.reorder")}
          className="ltr"
          value={f.reorder}
          onChange={(e) => setF({ ...f, reorder: e.target.value })}
        />
        {canOpening && (
          <>
            <Field
              label={t("product.openingQty")}
              className="ltr"
              value={f.qty}
              onChange={(e) => setF({ ...f, qty: e.target.value })}
            />
            <Field
              label={t("product.openingCost")}
              className="ltr"
              inputMode="numeric"
              value={f.cost}
              onChange={(e) => setF({ ...f, cost: e.target.value })}
            />
          </>
        )}
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={f.weighed}
          onChange={(e) => setF({ ...f, weighed: e.target.checked })}
        />
        {t("product.weighed")}
      </label>
      <InlineError message={error} />
    </Dialog>
  );
}
