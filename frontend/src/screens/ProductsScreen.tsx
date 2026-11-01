import { useCallback, useEffect, useState } from "react";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { DataTable, MoneyValue, QuantityValue, StatusBadge } from "../components/ui";
import { get } from "../http";
import { t } from "../i18n";
import { useSession } from "../session";
import type { Product } from "../types";
import { ProductForm } from "./ProductForm";

export function ProductsScreen() {
  const { user, readOnly } = useSession();
  const [items, setItems] = useState<Product[]>([]);
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const load = useCallback(() => {
    get<Product[]>(`/api/products/?q=${encodeURIComponent(q)}`)
      .then(setItems)
      .catch(() => setItems([]));
  }, [q]);
  useEffect(load, [load]);
  const canAdd =
    !readOnly && (user?.role === "owner" || user?.role === "manager" || user?.role === "stock");
  return (
    <AppShell
      title={t("product.title")}
      actions={
        canAdd ? <Button onClick={() => setAdding(true)}>{t("product.add")}</Button> : undefined
      }
    >
      <input
        className="search"
        placeholder={t("pos.search")}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <div className="card">
        <DataTable
          empty={t("product.empty")}
          columns={[
            { key: "name", label: t("product.name") },
            { key: "sku", label: t("product.sku") },
            { key: "price", label: t("product.price"), align: "end" },
            { key: "stock", label: t("product.stock"), align: "end" },
          ]}
          rows={items.map((p) => ({
            id: p.id,
            cells: {
              name: p.name_ar,
              sku: <span className="ltr">{p.sku}</span>,
              price: <MoneyValue amount={p.sale_price} />,
              stock:
                p.reorder_level_milli > 0 && p.stock_milli <= p.reorder_level_milli ? (
                  <StatusBadge tone="warning">
                    <QuantityValue milli={p.stock_milli} unit={p.unit.name_ar} />
                  </StatusBadge>
                ) : (
                  <QuantityValue milli={p.stock_milli} unit={p.unit.name_ar} />
                ),
            },
          }))}
        />
      </div>
      {adding && (
        <ProductForm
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
