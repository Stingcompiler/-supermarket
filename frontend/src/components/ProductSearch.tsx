import { useEffect, useState } from "react";
import { get } from "../http";
import type { Product } from "../types";

/** بحث صنف بالاسم أو الكود أو الباركود لاختياره في نموذج. */
export function ProductSearch(props: { placeholder: string; onPick: (p: Product) => void }) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Product[]>([]);
  useEffect(() => {
    if (!q.trim()) return;
    const timer = setTimeout(() => {
      get<Product[]>(`/api/products/?q=${encodeURIComponent(q.trim())}`)
        .then((r) => setRows(r.slice(0, 8)))
        .catch(() => setRows([]));
    }, 200);
    return () => clearTimeout(timer);
  }, [q]);
  return (
    <div className="product-search">
      <input
        className="search"
        aria-label={props.placeholder}
        placeholder={props.placeholder}
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          if (!e.target.value.trim()) setRows([]);
        }}
      />
      {rows.length > 0 && (
        <div className="picker-list floating">
          {rows.map((p) => (
            <button
              key={p.id}
              type="button"
              className="picker-row"
              onClick={() => {
                props.onPick(p);
                setQ("");
                setRows([]);
              }}
            >
              <strong>{p.name_ar}</strong>
              <span className="ltr">{p.sku}</span>
              <span>{p.unit.name_ar}</span>
              <span />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
