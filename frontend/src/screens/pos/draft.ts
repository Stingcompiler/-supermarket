/** السلة الجارية والمعلّقة محفوظة عند الخادم: إغلاق البرنامج أو انقطاع الكهرباء لا يضيعها. */
import { useCallback, useEffect, useRef } from "react";
import { get, HttpError, newKey, put } from "../../http";
import type { Customer, Product } from "../../types";
import type { CartLine } from "./cart";

export interface SavedCart {
  id: string;
  at: string;
  discount: string;
  customer: Customer | null;
  lines: CartLine[];
}

export interface Restored {
  cart: SavedCart | null;
  held: SavedCart[];
  dropped: number;
  completedSale: string | null;
}

interface CartJson extends Omit<SavedCart, "lines"> {
  lines: { product: Product; product_unit_id: string | null; qty_milli: number }[];
}

interface DraftJson {
  cart?: CartJson | null;
  held?: CartJson[];
  dropped_lines?: number;
  completed_sale?: string | null;
}

const fromJson = (c: CartJson): SavedCart => ({
  ...c,
  lines: c.lines.map((l) => ({
    key: newKey(),
    product: l.product,
    qtyMilli: l.qty_milli,
    unit: l.product.units.find((u) => u.id === l.product_unit_id),
  })),
});

export async function loadDraft(): Promise<Restored> {
  const d = await get<DraftJson>("/api/pos/draft/");
  return {
    cart: d.cart ? fromJson(d.cart) : null,
    held: Array.isArray(d.held) ? d.held.map(fromJson) : [],
    dropped: d.dropped_lines ?? 0,
    completedSale: d.completed_sale ?? null,
  };
}

const toJson = (c: SavedCart) => ({
  id: c.id,
  at: c.at,
  discount: c.discount,
  customer_id: c.customer?.id ?? null,
  lines: c.lines.map((l) => ({
    product_id: l.product.id,
    product_unit_id: l.unit?.id ?? null,
    qty_milli: l.qtyMilli,
  })),
});

export function draftBody(cart: SavedCart | null, held: SavedCart[]): string {
  return JSON.stringify({ cart: cart?.lines.length ? toJson(cart) : null, held: held.map(toJson) });
}

const EMPTY = draftBody(null, []);
export const SAVE_DELAY_MS = 300;
const RETRY_MS = 3000;

/**
 * يحفظ آخر حالة بعد كل تغيير بلحظات. طلب واحد في كل مرة وبالترتيب، فلا يكتب طلب قديم فوق أحدث.
 * `body` فارغ (null) حتى يكتمل الاسترجاع، وإلا مُسحت المسودة قبل قراءتها.
 */
export function useDraftSaver(body: string | null): (dirty: boolean) => void {
  const s = useRef({ latest: null as string | null, sent: EMPTY, busy: false });
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const retry = useRef<() => void>(() => undefined);
  const flush = useCallback(async () => {
    const st = s.current;
    if (st.busy) return;
    st.busy = true;
    try {
      while (st.latest !== null && st.latest !== st.sent) {
        const next = st.latest;
        await put("/api/pos/draft/", JSON.parse(next));
        st.sent = next;
      }
    } catch (err) {
      // بلا رد: نعيد لاحقاً. رفض صريح: التغيير التالي يعيد المحاولة
      if (!(err instanceof HttpError) || err.status === null)
        timer.current = setTimeout(() => retry.current(), RETRY_MS);
    } finally {
      st.busy = false;
    }
  }, []);

  useEffect(() => {
    retry.current = () => void flush();
  }, [flush]);

  useEffect(() => {
    if (body === null) return;
    s.current.latest = body;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), SAVE_DELAY_MS);
  }, [body, flush]);

  // مغادرة الشاشة قبل انقضاء المهلة لا تُفقد آخر بند
  useEffect(
    () => () => {
      clearTimeout(timer.current);
      void flush();
    },
    [flush],
  );

  // المحفوظ عند الخادم غير فارغ: الحالة الأولى تُكتب ولو كانت فارغة
  return useCallback((dirty: boolean) => {
    if (dirty) s.current.sent = "";
  }, []);
}
