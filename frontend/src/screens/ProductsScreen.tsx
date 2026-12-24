import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { DataTable, FilterPills, MoneyValue, QuantityValue, StatusBadge } from "../components/ui";
import { get, HttpError, post } from "../http";
import { t } from "../i18n";
import { useSession } from "../session";
import type { Product } from "../types";
import { ProductForm } from "./ProductForm";

const PAGE = 60; // PRODUCTS_PAGE في الخادم: دفعة كاملة تعني أن هناك المزيد

export function ProductsScreen() {
  const navigate = useNavigate();
  const { user, readOnly } = useSession();
  const [items, setItems] = useState<Product[]>([]);
  const [categories, setCategories] = useState<{ id: string; name_ar: string }[]>([]);
  const [category, setCategory] = useState("all");
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const [newCategory, setNewCategory] = useState("");
  const [catError, setCatError] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const request = useRef(0); // رد بحث قديم لا يستبدل الأحدث
  const fetchPage = useCallback(
    (offset: number) => {
      const id = ++request.current;
      const params =
        (category === "all" ? "" : `&category=${category}`) + (offset ? `&offset=${offset}` : "");
      get<Product[]>(`/api/products/?q=${encodeURIComponent(q)}${params}`)
        .then((rows) => {
          if (id !== request.current) return;
          setItems((prev) => (offset ? [...prev, ...rows] : rows));
          setMore(rows.length === PAGE);
        })
        .catch(() => {
          if (id === request.current && !offset) setItems([]);
        });
    },
    [q, category],
  );
  const load = useCallback(() => {
    fetchPage(0);
    get<{ id: string; name_ar: string }[]>("/api/categories/")
      .then(setCategories)
      .catch(() => setCategories([]));
  }, [fetchPage]);
  useEffect(load, [load]);
  const addCategory = async () => {
    setCatError(null);
    try {
      await post("/api/categories/", { name_ar: newCategory.trim() });
      setNewCategory("");
      load();
    } catch (err) {
      setCatError(err instanceof HttpError ? err.message : String(err));
    }
  };
  const canAdd =
    !readOnly && (user?.role === "owner" || user?.role === "manager" || user?.role === "stock");
  return (
    <AppShell
      title={t("product.title")}
      actions={
        canAdd ? (
          <>
            <Button onClick={() => navigate("/products/import")}>{t("import.open")}</Button>
            <Button onClick={() => setAdding(true)}>{t("product.add")}</Button>
          </>
        ) : undefined
      }
    >
      <FilterPills
        value={category}
        onChange={setCategory}
        options={[
          { value: "all", label: t("cust.all") },
          ...categories.map((c) => ({ value: c.id, label: c.name_ar })),
          { value: "none", label: t("product.noCategory") },
        ]}
      />
      {canAdd && (
        <div className="row">
          <input
            className="search"
            aria-label={t("product.categoryName")}
            placeholder={t("product.categoryName")}
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value)}
          />
          <Button onClick={addCategory} disabled={!newCategory.trim()}>
            {t("product.addCategory")}
          </Button>
          {catError && <span className="inline-error">{catError}</span>}
        </div>
      )}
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
            onClick: () => navigate(`/products/${p.id}`),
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
        {more && (
          <div className="row">
            <Button onClick={() => fetchPage(items.length)}>{t("product.more")}</Button>
          </div>
        )}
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
