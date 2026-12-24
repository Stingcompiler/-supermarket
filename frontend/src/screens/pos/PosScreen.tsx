import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Footer } from "../../components/Footer";
import { QuickPrefs } from "../../components/QuickPrefs";
import { BlockingBanner } from "../../components/Shell";
import { ProgressStage } from "../../components/kit";
import {
  BigAmountInput,
  Dialog,
  Field,
  InlineError,
  MoneyValue,
  PosterBackground,
  QuantityValue,
  StatusBadge,
} from "../../components/ui";
import { dateTime, money, parseAmount, parseQtyMilli } from "../../format";
import { get, HttpError, newKey, post } from "../../http";
import { t } from "../../i18n";
import { useSession } from "../../session";
import { normalize } from "../../textnorm";
import type { Customer, Product, Sale, ShiftPreview, User } from "../../types";
import { CustomerForm } from "../CustomersScreen";
import { LoginForm } from "../LoginScreen";
import { OpenShiftForm } from "../ShiftScreen";
import {
  cartTotal,
  lineTotal,
  plan,
  unitName,
  unitPrice,
  type CartLine,
  type CartUnit,
  type Method,
} from "./cart";
import { draftBody, loadDraft, useDraftSaver, type SavedCart } from "./draft";

export type Phase =
  | { kind: "idle" }
  | { kind: "submitting" }
  | { kind: "checking"; detail: string }
  | { kind: "success"; sale: Sale; result: Record<string, unknown> }
  | { kind: "failed"; detail: string };

type PrintState =
  { kind: "none" } | { kind: "busy" } | { kind: "ok" } | { kind: "failed"; detail: string };

export interface ReferenceUse {
  number: string;
  customer: string;
  amount: number;
  at: string;
}

type DialogState =
  null | "customer" | "newCustomer" | "held" | "supervisor" | "duplicate" | { weigh: Product };

interface RestoreNote {
  cart: boolean;
  dropped: number;
  completedSale: string | null;
}

export const RETRY_BASE_MS = 2000;

/** بحث الخادم في كل الأصناف (الاسم أو الكود أو الباركود). */
async function searchProducts(q: string): Promise<Product[]> {
  const rows = await get<Product[]>(`/api/products/?q=${encodeURIComponent(q)}`);
  return Array.isArray(rows) ? rows : [];
}

export function PosScreen() {
  const navigate = useNavigate();
  const { user, setUser, status } = useSession();
  const [shift, setShift] = useState<ShiftPreview | null | undefined>(undefined);
  const [products, setProducts] = useState<Product[]>([]);
  const [search, setSearch] = useState("");
  // الشبكة تحمل أول دفعة من الأصناف فقط؛ ما يُكتب يُبحث عنه في الخادم أيضاً
  const [found, setFound] = useState<{ q: string; rows: Product[] }>({ q: "", rows: [] });
  const [searchError, setSearchError] = useState<string | null>(null);
  const [lines, setLines] = useState<CartLine[]>([]);
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [methods, setMethods] = useState<Set<Method>>(new Set(["cash"]));
  const [cashText, setCashText] = useState("");
  const [bankText, setBankText] = useState("");
  const [bankRef, setBankRef] = useState("");
  const [bankReceiver, setBankReceiver] = useState("");
  const [duplicateUses, setDuplicateUses] = useState<ReferenceUse[]>([]);
  // المرجع الذي أكّد الكاشير تكراره؛ تغيير المرجع يعيد السؤال
  const duplicateOk = useRef<string | null>(null);
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [print, setPrint] = useState<PrintState>({ kind: "none" });
  const [held, setHeld] = useState<SavedCart[]>([]);
  const [cartId, setCartId] = useState(newKey);
  const [draftLoaded, setDraftLoaded] = useState(false);
  const [restoreNote, setRestoreNote] = useState<RestoreNote | null>(null);
  const [dialog, setDialog] = useState<DialogState>(null);
  const [locked, setLocked] = useState<string | null>(null);
  const [supervisorReason, setSupervisorReason] = useState<"credit" | "negative" | "discount">(
    "credit",
  );
  const [discountText, setDiscountText] = useState("");
  // الرصيد المقدم للعميل يُستخدم افتراضياً إن وُجد؛ الخادم يطبّقه ويحسب الأرقام النهائية
  const [useCredit, setUseCredit] = useState(true);
  const searchRef = useRef<HTMLInputElement>(null);
  const keyRef = useRef<string | null>(null);

  const loadProducts = useCallback(() => {
    get<Product[]>("/api/products/")
      .then(setProducts)
      .catch(() => setProducts([]));
  }, []);
  const loadShift = useCallback(() => {
    get<{ shift: ShiftPreview | null }>("/api/shift/current/")
      .then((r) => setShift(r.shift))
      .catch(() => setShift(null));
  }, []);
  useEffect(() => {
    loadProducts();
    loadShift();
  }, [loadProducts, loadShift]);

  const linesRef = useRef<CartLine[]>([]);
  useEffect(() => {
    linesRef.current = lines;
  }, [lines]);
  const markDraftDirty = useDraftSaver(
    draftLoaded
      ? draftBody(
          phase.kind === "success"
            ? null
            : { id: cartId, at: "", discount: discountText, customer, lines },
          held,
        )
      : null,
  );
  useEffect(() => {
    let stale = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const attempt = (left: number) =>
      loadDraft()
        .then((r) => {
          if (stale) return;
          let restoredHeld = r.held;
          if (r.cart && linesRef.current.length) {
            // بدأ الكاشير فاتورة قبل وصول الرد: المحفوظة تنضم إلى المعلّقة ولا تستبدلها
            restoredHeld = [...r.held, { ...r.cart, at: new Date().toISOString() }];
          } else if (r.cart) {
            setCartId(r.cart.id);
            setLines(r.cart.lines);
            setCustomer(r.cart.customer);
            setDiscountText(r.cart.discount);
          }
          if (restoredHeld.length) setHeld((h) => [...restoredHeld, ...h]);
          if (r.cart || r.dropped || r.completedSale)
            setRestoreNote({
              cart: !!r.cart,
              dropped: r.dropped,
              completedSale: r.completedSale,
            });
          markDraftDirty(!!(r.cart || r.held.length || r.dropped || r.completedSale));
          setDraftLoaded(true);
        })
        .catch(() => {
          if (stale) return;
          // لا نحفظ فوق مسودة لم نقرأها؛ بعد المحاولات يعمل البيع بلا استرجاع
          if (left > 0) timer = setTimeout(() => attempt(left - 1), RETRY_BASE_MS);
        });
    attempt(3);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [markDraftDirty]);
  useEffect(() => {
    const q = search.trim();
    if (!q || q.includes("*")) return;
    let stale = false;
    const timer = setTimeout(() => {
      searchProducts(q)
        .then((rows) => !stale && setFound({ q, rows }))
        .catch(() => undefined); // بلا رد: تبقى نتائج الدفعة المحمّلة
    }, 200);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [search, products]);

  // خصم الفاتورة (أمر العمل 6.3): الخادم يفرض حد الدور؛ هنا عرض الحد وتوجيه الاعتماد فقط
  const gross = cartTotal(lines);
  const discountRaw = discountText.trim() ? parseAmount(discountText) : 0;
  const discountInvalid = discountRaw === null || discountRaw > gross;
  const discount = discountInvalid ? 0 : (discountRaw ?? 0);
  const limitPermille = user?.discount_limit_permille ?? 0;
  const discountLimit = Math.floor((gross * limitPermille) / 1000);
  const discountOverLimit = discount > 0 && limitPermille < 1000 && discount > discountLimit;
  const total = gross - discount;
  const cashGiven = cashText.trim() ? parseAmount(cashText) : null;
  const bankGiven = bankText.trim() ? parseAmount(bankText) : null;
  const p = plan(total, methods, cashGiven, bankGiven);
  const addedDebt = p.credit + p.bank;
  // الرصيد المقدم يسدد الجزء الآجل؛ الخادم يحسب القيمة النهائية
  const applyCredit = useCredit && p.credit > 0 && (customer?.credit ?? 0) > 0;
  const creditOffset = applyCredit ? Math.min(customer?.credit ?? 0, addedDebt) : 0;
  const debtAfter = (customer?.receivable ?? 0) + addedDebt - creditOffset;
  const overLimit = !!customer && addedDebt > creditOffset && debtAfter > customer.credit_limit;

  const filtered = useMemo(() => {
    const q = search.trim();
    if (!q || q.includes("*")) return products;
    const name = normalize(q);
    const local = products.filter(
      (x) =>
        normalize(x.name_ar).includes(name) ||
        x.sku.toLowerCase() === q.toLowerCase() ||
        x.barcodes.includes(q),
    );
    const ids = new Set(local.map((x) => x.id));
    return found.q === q ? [...local, ...found.rows.filter((x) => !ids.has(x.id))] : local;
  }, [products, search, found]);

  const addLine = (product: Product, qtyMilli: number, unit?: CartUnit) => {
    setLines((prev) => {
      // الموزون يبقى بنوداً منفصلة (كل وزنة بند)، والبقية تُجمع بنفس الصنف والوحدة
      const existing = product.is_weighed
        ? undefined
        : prev.find((l) => l.product.id === product.id && l.unit?.id === unit?.id);
      if (existing)
        return prev.map((l) => (l === existing ? { ...l, qtyMilli: l.qtyMilli + qtyMilli } : l));
      return [...prev, { key: newKey(), product, qtyMilli, unit }];
    });
    setSearch("");
    setSearchError(null);
    searchRef.current?.focus();
  };

  const pickProduct = (product: Product, explicitQty?: number) => {
    // باركود الميزان يحمل الكمية؛ باركود الوحدة (كرتونة) يحمل الوحدة
    const scaleQty = typeof product.qty_milli === "number" ? product.qty_milli : undefined;
    const unit = product.product_unit_id
      ? product.units.find((u) => u.id === product.product_unit_id)
      : undefined;
    if (product.is_weighed && explicitQty === undefined && scaleQty === undefined && !unit) {
      setDialog({ weigh: product });
      return;
    }
    addLine(product, scaleQty ?? explicitQty ?? 1000, unit);
  };

  const onSearchEnter = async () => {
    const raw = search.trim();
    if (!raw) return;
    const m = raw.match(/^(\d+(?:\.\d{1,3})?)\*(.+)$/);
    const qtyMilli = m ? (parseQtyMilli(m[1]) ?? undefined) : undefined;
    const code = m ? m[2].trim() : raw;
    try {
      const prod = await get<Product>(`/api/products/barcode/${encodeURIComponent(code)}/`);
      pickProduct(prod, qtyMilli);
      return;
    } catch (err) {
      if (!(err instanceof HttpError) || err.status !== 404) {
        setSearchError(err instanceof Error ? err.message : String(err));
        return;
      }
    }
    const exact = (x: Product) => x.sku.toLowerCase() === code.toLowerCase() || x.name_ar === code;
    let matches = products.filter(exact);
    if (!matches.length) {
      try {
        matches = (await searchProducts(code)).filter(exact);
      } catch (err) {
        setSearchError(err instanceof Error ? err.message : String(err));
        return;
      }
    }
    if (matches.length === 1) pickProduct(matches[0], qtyMilli);
    else setSearchError(t("pos.unknownBarcode")); // النص يبقى في الحقل
  };

  const resetSale = () => {
    setCartId(newKey());
    setRestoreNote(null);
    setBankReceiver("");
    duplicateOk.current = null;
    setLines([]);
    setDiscountText("");
    setCustomer(null);
    setMethods(new Set(["cash"]));
    setCashText("");
    setBankText("");
    setBankRef("");
    setPhase({ kind: "idle" });
    setPrint({ kind: "none" });
    keyRef.current = null;
    searchRef.current?.focus();
  };

  const submit = async (supervisor?: { username: string; pin: string; reason: string }) => {
    if (!lines.length) return;
    if (discountInvalid) return setPhase({ kind: "failed", detail: t("pos.discountInvalid") });
    if (!p.valid) return setPhase({ kind: "failed", detail: t("pos.paymentsMismatch") });
    if ((p.credit > 0 || p.bank > 0) && !customer)
      return setPhase({ kind: "failed", detail: t("pos.creditNeedsCustomer") });
    if (p.bank > 0 && !bankRef.trim())
      return setPhase({ kind: "failed", detail: t("pos.bankNeedsRef") });
    if (supervisor || !keyRef.current) keyRef.current = newKey();
    const key = keyRef.current;
    const body = {
      lines: lines.map((l) => ({
        product_id: l.product.id,
        qty_milli: l.qtyMilli,
        product_unit_id: l.unit?.id ?? null,
      })),
      payments: [
        { method: "cash", amount: p.cash },
        {
          method: "bank",
          amount: p.bank,
          reference: bankRef.trim(),
          received_by: bankReceiver.trim(),
        },
        { method: "credit", amount: p.credit },
      ].filter((x) => x.amount > 0),
      customer_id: customer?.id ?? null,
      discount,
      supervisor,
      cart_id: cartId,
      use_credit: applyCredit,
      confirm_duplicate_reference: p.bank > 0 && duplicateOk.current === bankRef.trim(),
    };
    setPhase({ kind: "submitting" });
    // بلا رد مؤكد نعيد الطلب بنفس المفتاح حتى نعرف النتيجة؛ لا تُمسح السلة قبلها.
    for (let attempt = 0; ; attempt++) {
      try {
        const r = await post<{ sale: Sale; result: Record<string, unknown> }>(
          "/api/sales/",
          body,
          key,
          20000,
        );
        setRestoreNote(null);
        setPhase({ kind: "success", sale: r.sale, result: r.result });
        setDialog(null);
        loadProducts();
        loadShift();
        return;
      } catch (err) {
        if (err instanceof HttpError && err.status !== null) {
          keyRef.current = null;
          if (err.code === "duplicate_reference") {
            setDuplicateUses((err.body.uses as ReferenceUse[] | undefined) ?? []);
            setPhase({ kind: "idle" });
            setDialog("duplicate");
            return;
          }
          if (err.code === "discount_over_limit" && !supervisor) {
            setSupervisorReason("discount");
            setPhase({ kind: "idle" });
            setDialog("supervisor");
            return;
          }
          if (err.code === "credit_limit_exceeded" && !supervisor) {
            setSupervisorReason("credit");
            setPhase({ kind: "idle" });
            setDialog("supervisor");
            return;
          }
          if (err.code === "insufficient_stock" && !supervisor && status?.allow_negative_stock) {
            setSupervisorReason("negative");
            setPhase({ kind: "idle" });
            setDialog("supervisor");
            return;
          }
          setPhase({ kind: "failed", detail: err.message });
          return;
        }
        setPhase({ kind: "checking", detail: err instanceof Error ? err.message : String(err) });
        await new Promise((r) => setTimeout(r, Math.min(RETRY_BASE_MS + attempt * 1000, 8000)));
      }
    }
  };

  const printSale = async (copy: boolean) => {
    if (phase.kind !== "success") return;
    setPrint({ kind: "busy" });
    try {
      await post(`/api/sales/${phase.sale.id}/print/`, { copy }, undefined, 30000);
      setPrint({ kind: "ok" });
    } catch (err) {
      setPrint({ kind: "failed", detail: err instanceof HttpError ? err.message : String(err) });
    }
  };

  const currentCart = (): SavedCart => ({
    id: cartId,
    lines,
    customer,
    discount: discountText,
    at: new Date().toISOString(),
  });
  const hold = () => {
    if (!lines.length) return;
    setHeld((h) => [...h, currentCart()]);
    resetSale();
  };

  const busy = phase.kind === "submitting" || phase.kind === "checking";
  const keyHandler = useRef<(e: KeyboardEvent) => void>(() => undefined);
  useEffect(() => {
    keyHandler.current = (e: KeyboardEvent) => {
      if (locked || dialog) return;
      if (e.key === "F2") {
        e.preventDefault();
        searchRef.current?.focus();
      } else if (e.key === "F4") {
        e.preventDefault();
        setDialog("customer");
      } else if (e.key === "F8") {
        e.preventDefault();
        if (!busy && phase.kind !== "success") hold();
      } else if (e.key === "F9") {
        e.preventDefault();
        if (phase.kind === "idle" || phase.kind === "failed") submit();
      }
    };
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => keyHandler.current(e);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const toggleMethod = (m: Method) => {
    setMethods((prev) => {
      const next = new Set(prev);
      if (next.has(m)) next.delete(m);
      else next.add(m);
      return next.size ? next : prev;
    });
  };

  if (shift === undefined)
    return (
      <PosterBackground>
        <p>{t("common.loading")}</p>
      </PosterBackground>
    );
  if (shift === null) {
    return (
      <PosterBackground>
        <div className="glass-card wizard">
          <h1 className="wizard-title">{t("pos.noShift")}</h1>
          <OpenShiftForm onOpened={(s) => setShift(s)} />
          <Button variant="text" onClick={() => navigate("/dashboard")}>
            {t("nav.dashboard")}
          </Button>
        </div>
      </PosterBackground>
    );
  }

  if (locked) {
    return (
      <PosterBackground>
        <div className="glass-card wizard">
          <h1 className="wizard-title">{t("lock.title")}</h1>
          <p>
            {t("lock.by")}: {locked}
          </p>
          <p>{t("lock.body")}</p>
          <LoginForm
            onDone={(u: User) => {
              setUser(u);
              setLocked(null);
            }}
          />
        </div>
      </PosterBackground>
    );
  }

  return (
    <div className="pos">
      {/* القاعدة 12: المانع (امتلاء القرص) يصل للكاشير؛ المتابعة لا تقاطع البيع */}
      <BlockingBanner />
      <header className="pos-head">
        <div className="brand">
          <span className="brand-mark">ر</span>
          <span className="brand-text">
            <strong>{t("pos.title")}</strong>
            <small>{status?.store_name}</small>
          </span>
        </div>
        <span className="pos-keys">{t("pos.keys")}</span>
        <div className="topbar-actions">
          <Button variant="text" onClick={() => navigate("/dashboard")}>
            {t("nav.dashboard")}
          </Button>
          <Button variant="text" onClick={() => setLocked(user?.display_name ?? "")}>
            {t("nav.lock")}
          </Button>
          <QuickPrefs />
          <div className="user-chip">
            <span className="avatar">{user?.display_name.slice(0, 1)}</span>
            <span>
              <strong>{user?.display_name}</strong>
              <small>{user?.role_label}</small>
            </span>
          </div>
        </div>
      </header>
      <div className="shift-bar">
        <span>
          <strong className="ltr">{shift.number}</strong> · {t("pos.shiftOpened")}{" "}
          <span className="ltr">{dateTime(shift.opened_at)}</span>
        </span>
        <span>
          {shift.opened_by} · {t("pos.openingCash")} <MoneyValue amount={shift.opening_cash} />
        </span>
        {shift.opened_by_id === user?.id && (
          <span>
            {t("pos.myShiftSales")} <MoneyValue amount={shift.sales_total} />
          </span>
        )}
      </div>
      <div className="pos-body">
        <section className="pos-work">
          <div className="row">
            <input
              ref={searchRef}
              className="search search-pos"
              autoFocus
              aria-label={t("pos.search")}
              placeholder={t("pos.search")}
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setSearchError(null);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  onSearchEnter();
                }
              }}
              aria-invalid={!!searchError}
            />
            <span className="kbd">F2</span>
            <Button onClick={() => setDialog("held")}>
              {t("pos.held")} <span className="ltr">({held.length})</span>
            </Button>
          </div>
          <InlineError message={searchError} />
          <div className="tiles">
            {filtered.map((prod) => (
              <button
                key={prod.id}
                type="button"
                className="tile"
                disabled={prod.stock_milli <= 0 || busy || phase.kind === "success"}
                onClick={() => pickProduct(prod)}
              >
                <span className="tile-initial">{prod.name_ar.slice(0, 1)}</span>
                <span className="tile-name">{prod.name_ar}</span>
                <span className="tile-unit">{prod.unit.name_ar}</span>
                <MoneyValue amount={prod.sale_price} />
                {prod.stock_milli <= 0 ? (
                  <StatusBadge tone="danger">{t("pos.outOfStock")}</StatusBadge>
                ) : (
                  <StatusBadge
                    tone={
                      prod.reorder_level_milli && prod.stock_milli <= prod.reorder_level_milli
                        ? "warning"
                        : "success"
                    }
                  >
                    <QuantityValue milli={prod.stock_milli} />
                  </StatusBadge>
                )}
              </button>
            ))}
          </div>
        </section>
        <aside className="invoice">
          {phase.kind === "success" ? (
            <div className="stack">
              <Alert tone="success" title={`${t("pos.successTitle")} ${phase.sale.number}`}>
                <p>
                  {t("pos.total")}: <MoneyValue amount={phase.sale.total} big />
                </p>
                {p.change > 0 && (
                  <p>
                    {t("pos.change")}: <MoneyValue amount={p.change} />
                  </p>
                )}
              </Alert>
              {print.kind === "ok" && <Alert tone="success" title={t("pos.printed")} />}
              {print.kind === "failed" && (
                <Alert tone="warning" title={t("pos.printFailed")}>
                  <p>{print.detail}</p>
                </Alert>
              )}
              <div className="row">
                <Button
                  onClick={() => printSale(print.kind === "ok" || print.kind === "failed")}
                  disabled={print.kind === "busy"}
                >
                  {print.kind === "failed" ? t("pos.reprint") : t("pos.print")}
                </Button>
                <Button variant="text" onClick={() => navigate(`/sales/${phase.sale.id}`)}>
                  {t("pos.viewInvoice")}
                </Button>
                <Button variant="primary" size="lg" autoFocus onClick={resetSale}>
                  {t("pos.newSale")}
                </Button>
              </div>
            </div>
          ) : (
            <>
              <div className="invoice-head">
                <strong>{t("pos.invoice")}</strong>
                <span>
                  <span className="ltr">{lines.length}</span> {t("pos.items")}
                </span>
              </div>
              <button
                type="button"
                className="customer-card"
                onClick={() => setDialog("customer")}
                disabled={busy}
              >
                <span className="avatar">{customer ? customer.name.slice(0, 1) : "—"}</span>
                <span>
                  <strong>{customer ? customer.name : t("pos.noCustomer")}</strong>
                  {customer && (
                    <small>
                      {t("pos.customerDebt")}{" "}
                      <span className="ltr">{money(customer.receivable)}</span> · {t("pos.limit")}{" "}
                      <span className="ltr">{money(customer.credit_limit)}</span>
                    </small>
                  )}
                </span>
                <span className="kbd">F4</span>
              </button>
              {restoreNote && (
                <Alert
                  tone={restoreNote.dropped ? "warning" : "info"}
                  title={
                    restoreNote.completedSale
                      ? `${t("pos.restoredCompleted")} ${restoreNote.completedSale}`
                      : restoreNote.cart
                        ? t("pos.restored")
                        : t("pos.restoredHeld")
                  }
                >
                  {restoreNote.dropped > 0 && (
                    <p>
                      {t("pos.restoredDropped")} <span className="ltr">{restoreNote.dropped}</span>
                    </p>
                  )}
                </Alert>
              )}
              <div className="cart">
                {!lines.length && <p className="hint">{t("pos.empty")}</p>}
                {lines.map((l) => (
                  <div key={l.key} className="cart-line">
                    <div>
                      <strong>{l.product.name_ar}</strong>
                      <small>
                        <span className="ltr">{money(unitPrice(l))}</span> ×{" "}
                        <QuantityValue milli={l.qtyMilli} unit={unitName(l)} />
                      </small>
                    </div>
                    <div className="qty-controls">
                      <button
                        type="button"
                        aria-label="+"
                        disabled={busy}
                        onClick={() =>
                          setLines(
                            lines.map((x) => (x === l ? { ...x, qtyMilli: x.qtyMilli + 1000 } : x)),
                          )
                        }
                      >
                        +
                      </button>
                      <button
                        type="button"
                        aria-label="−"
                        disabled={busy}
                        onClick={() =>
                          setLines(
                            l.qtyMilli <= 1000
                              ? lines.filter((x) => x !== l)
                              : lines.map((x) =>
                                  x === l ? { ...x, qtyMilli: x.qtyMilli - 1000 } : x,
                                ),
                          )
                        }
                      >
                        −
                      </button>
                    </div>
                    <MoneyValue amount={lineTotal(l)} />
                  </div>
                ))}
              </div>
              {lines.length > 0 && (
                <div className="pos-discount">
                  <Field
                    label={t("pos.discount")}
                    className="ltr"
                    inputMode="numeric"
                    value={discountText}
                    disabled={busy}
                    error={discountInvalid ? t("pos.discountInvalid") : undefined}
                    hint={
                      limitPermille >= 1000
                        ? undefined
                        : `${t("pos.discountYourLimit")} ${money(discountLimit)}`
                    }
                    onChange={(e) => setDiscountText(e.target.value)}
                  />
                  {discountOverLimit && (
                    <StatusBadge tone="warning">{t("pos.discountNeedsApproval")}</StatusBadge>
                  )}
                </div>
              )}
              <div className="invoice-total">
                <span>{t("pos.total")}</span>
                <MoneyValue amount={total} big />
              </div>
              <div className="segmented" role="group">
                {(["cash", "bank", "credit"] as Method[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    aria-pressed={methods.has(m)}
                    data-active={methods.has(m) ? "true" : undefined}
                    onClick={() => toggleMethod(m)}
                    disabled={busy}
                  >
                    {t(m === "cash" ? "pos.cash" : m === "bank" ? "pos.bank" : "pos.credit")}
                  </button>
                ))}
              </div>
              {methods.has("cash") && (
                <BigAmountInput
                  label={t("pos.cashAmount")}
                  value={cashText}
                  onChange={setCashText}
                />
              )}
              {methods.has("bank") && (
                <div className="grid-2">
                  {(methods.has("cash") || methods.has("credit")) && (
                    <Field
                      label={t("pos.bankAmount")}
                      className="ltr"
                      inputMode="numeric"
                      value={bankText}
                      onChange={(e) => setBankText(e.target.value)}
                    />
                  )}
                  <Field
                    label={t("pos.bankRef")}
                    className="ltr"
                    value={bankRef}
                    onChange={(e) => setBankRef(e.target.value)}
                  />
                  <Field
                    label={t("pos.bankReceiver")}
                    value={bankReceiver}
                    onChange={(e) => setBankReceiver(e.target.value)}
                  />
                </div>
              )}
              {customer && customer.credit > 0 && (
                <label className="check">
                  <input
                    type="checkbox"
                    checked={useCredit && p.credit > 0}
                    disabled={busy || p.credit <= 0}
                    onChange={(e) => setUseCredit(e.target.checked)}
                  />
                  {t("pos.useCredit")} — {t("pos.creditAvailable")}{" "}
                  <MoneyValue amount={customer.credit} />
                  {p.credit <= 0 && <small>{t("pos.useCreditHint")}</small>}
                </label>
              )}
              {addedDebt > 0 && (
                <div
                  className="credit-notice"
                  data-tone={overLimit ? "danger" : "warning"}
                  role="status"
                >
                  <strong>
                    {t("pos.creditPart")}: <MoneyValue amount={addedDebt} />
                  </strong>
                  {customer ? (
                    <span>
                      {t("pos.debtAfter")} <span className="ltr">{money(debtAfter)}</span>{" "}
                      {t("pos.of")} <span className="ltr">{money(customer.credit_limit)}</span> —{" "}
                      {overLimit ? t("pos.overLimit") : t("pos.withinLimit")}
                    </span>
                  ) : (
                    <span>{t("pos.creditNeedsCustomer")}</span>
                  )}
                  {p.bank > 0 && <span>{t("stmt.pending")}</span>}
                </div>
              )}
              {p.change > 0 && (
                <p>
                  {t("pos.change")}: <MoneyValue amount={p.change} />
                </p>
              )}
              {phase.kind === "checking" && (
                <div className="alert" data-tone="warning">
                  <ProgressStage stage={t("pos.checking")} percent={null} />
                  <p className="hint">{t("pos.checkingHint")}</p>
                  <p className="hint ltr">{phase.detail}</p>
                </div>
              )}
              {phase.kind === "failed" && (
                <Alert tone="danger" title={t("pos.failed")}>
                  <p>{phase.detail}</p>
                  <p>{t("pos.cartKept")}</p>
                </Alert>
              )}
              <div className="invoice-actions">
                <Button onClick={hold} disabled={busy || !lines.length}>
                  {t("pos.hold")}
                </Button>
                <Button variant="danger" onClick={resetSale} disabled={busy || !lines.length}>
                  {t("pos.clear")}
                </Button>
                <Button
                  variant="primary"
                  size="lg"
                  onClick={() => submit()}
                  disabled={busy || !lines.length}
                >
                  {t("pos.complete")} <span className="kbd">F9</span>
                </Button>
              </div>
            </>
          )}
        </aside>
      </div>
      <Footer showStatus />

      {dialog === "customer" && (
        <CustomerPicker
          onClose={() => setDialog(null)}
          onPick={(c) => {
            setCustomer(c);
            setDialog(null);
          }}
          onNew={() => setDialog("newCustomer")}
        />
      )}
      {dialog === "newCustomer" && (
        <CustomerForm
          onClose={() => setDialog(null)}
          onSaved={(c) => {
            setCustomer(c);
            setDialog(null);
          }}
        />
      )}
      {dialog === "held" && (
        <Dialog title={t("pos.held")} onClose={() => setDialog(null)}>
          {!held.length && <p>{t("pos.heldEmpty")}</p>}
          {held.map((h) => (
            <div key={h.id} className="row">
              <span className="ltr">{dateTime(h.at)}</span>
              <span>{h.customer?.name ?? t("pos.noCustomer")}</span>
              <MoneyValue amount={cartTotal(h.lines)} />
              <Button
                size="sm"
                onClick={() => {
                  setHeld((x) => {
                    const rest = x.filter((y) => y.id !== h.id);
                    return lines.length ? [...rest, currentCart()] : rest;
                  });
                  setCartId(h.id);
                  duplicateOk.current = null; // تأكيد التكرار لفاتورته وحدها
                  setDiscountText(h.discount);
                  setLines(h.lines);
                  setCustomer(h.customer);
                  setDialog(null);
                }}
              >
                {t("pos.restoreHeld")}
              </Button>
            </div>
          ))}
        </Dialog>
      )}
      {dialog === "duplicate" && (
        <Dialog
          title={t("pos.duplicateRef")}
          tone="warning"
          busy={busy}
          onClose={() => setDialog(null)}
          footer={
            <div className="row-end">
              <Button variant="text" onClick={() => setDialog(null)} disabled={busy}>
                {t("pos.duplicateFix")}
              </Button>
              <Button
                variant="danger"
                disabled={busy}
                onClick={() => {
                  duplicateOk.current = bankRef.trim();
                  setDialog(null);
                  void submit();
                }}
              >
                {t("pos.duplicateContinue")}
              </Button>
            </div>
          }
        >
          <DuplicateUses uses={duplicateUses} />
        </Dialog>
      )}
      {dialog === "supervisor" && (
        <SupervisorApproval
          reason={supervisorReason}
          onClose={() => setDialog(null)}
          onApprove={(s) => submit(s)}
          busy={busy}
          error={phase.kind === "failed" ? phase.detail : null}
        />
      )}
      {dialog !== null && typeof dialog === "object" && (
        <WeighDialog
          product={dialog.weigh}
          onClose={() => setDialog(null)}
          onAdd={(milli) => {
            const product = dialog.weigh;
            setDialog(null);
            addLine(product, milli);
          }}
        />
      )}
    </div>
  );
}

/** أين استُعمل مرجع التحويل من قبل (من الخادم). */
export function DuplicateUses({ uses }: { uses: ReferenceUse[] }) {
  return (
    <>
      <p>{t("pos.duplicateBody")}</p>
      {uses.map((u) => (
        <p key={u.number}>
          <strong className="ltr">{u.number}</strong> · {u.customer} ·{" "}
          <MoneyValue amount={u.amount} /> · <span className="ltr">{dateTime(u.at)}</span>
        </p>
      ))}
    </>
  );
}

function CustomerPicker(props: {
  onClose: () => void;
  onPick: (c: Customer) => void;
  onNew: () => void;
}) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Customer[]>([]);
  useEffect(() => {
    get<{ results: Customer[] }>(`/api/customers/?q=${encodeURIComponent(q)}`)
      .then((r) => setRows(r.results))
      .catch(() => setRows([]));
  }, [q]);
  return (
    <Dialog
      title={t("pos.chooseCustomer")}
      onClose={props.onClose}
      footer={<Button onClick={props.onNew}>{t("cust.add")}</Button>}
    >
      <input
        className="search"
        autoFocus
        aria-label={t("common.search")}
        value={q}
        placeholder={t("common.search")}
        onChange={(e) => setQ(e.target.value)}
      />
      <div className="picker-list">
        {rows.map((c) => (
          <button key={c.id} type="button" className="picker-row" onClick={() => props.onPick(c)}>
            <strong>{c.name}</strong>
            <span className="ltr">{c.phone}</span>
            <span>
              {t("pos.customerDebt")} <MoneyValue amount={c.receivable} />
            </span>
            <span>
              {c.credit_allowed ? (
                <>
                  {t("pos.limit")} <MoneyValue amount={c.credit_limit} />
                </>
              ) : (
                t("cust.noCredit")
              )}
            </span>
          </button>
        ))}
      </div>
    </Dialog>
  );
}

export function SupervisorApproval(props: {
  reason: "credit" | "negative" | "discount";
  onClose: () => void;
  onApprove: (s: { username: string; pin: string; reason: string }) => void;
  busy: boolean;
  error: string | null;
}) {
  const [users, setUsers] = useState<{ username: string; display_name: string; role: string }[]>(
    [],
  );
  const [username, setUsername] = useState("");
  const [pin, setPin] = useState("");
  const [reason, setReason] = useState("");
  useEffect(() => {
    get<{ username: string; display_name: string; role: string }[]>("/api/auth/users/")
      .then((u) => {
        const sup = u.filter((x) => x.role === "owner" || x.role === "manager");
        setUsers(sup);
        if (sup.length) setUsername(sup[0].username);
      })
      .catch(() => setUsers([]));
  }, []);
  return (
    <Dialog
      title={
        props.reason === "negative"
          ? t("pos.negativeTitle")
          : props.reason === "discount"
            ? t("pos.discountTitle")
            : t("pos.supervisorTitle")
      }
      onClose={props.onClose}
      busy={props.busy}
      tone="warning"
      footer={
        <>
          <Button onClick={props.onClose} disabled={props.busy}>
            {t("common.cancel")}
          </Button>
          <Button
            variant="primary"
            disabled={props.busy || !pin || !reason.trim()}
            loading={props.busy}
            onClick={() => props.onApprove({ username, pin, reason: reason.trim() })}
          >
            {t("pos.supervisorApprove")}
          </Button>
        </>
      }
    >
      <p>
        {props.reason === "negative"
          ? t("pos.negativeBody")
          : props.reason === "discount"
            ? t("pos.discountBody")
            : t("pos.supervisorBody")}
      </p>
      <div className="field">
        <label htmlFor="sup-user">{t("pos.supervisorUser")}</label>
        <select id="sup-user" value={username} onChange={(e) => setUsername(e.target.value)}>
          {users.map((u) => (
            <option key={u.username} value={u.username}>
              {u.display_name}
            </option>
          ))}
        </select>
      </div>
      <Field
        label={t("pos.supervisorPin")}
        type="password"
        className="ltr"
        value={pin}
        onChange={(e) => setPin(e.target.value)}
      />
      <Field
        label={t("pos.supervisorReason")}
        value={reason}
        maxLength={200}
        onChange={(e) => setReason(e.target.value)}
      />
      <InlineError message={props.error} />
    </Dialog>
  );
}

export function WeighDialog(props: {
  product: Product;
  onClose: () => void;
  onAdd: (milli: number) => void;
}) {
  const [weight, setWeight] = useState("");
  const [amount, setAmount] = useState("");
  const fromAmount = parseAmount(amount);
  const milli = weight.trim()
    ? parseQtyMilli(weight)
    : fromAmount !== null && props.product.sale_price
      ? Math.round((fromAmount * 1000) / props.product.sale_price)
      : null;
  return (
    <Dialog
      title={`${t("pos.weighTitle")} — ${props.product.name_ar}`}
      onClose={props.onClose}
      footer={
        <Button variant="primary" disabled={!milli} onClick={() => milli && props.onAdd(milli)}>
          {t("pos.add")}
        </Button>
      }
    >
      <Field
        label={t("pos.weightKg")}
        className="ltr"
        inputMode="decimal"
        autoFocus
        value={weight}
        onChange={(e) => {
          setWeight(e.target.value);
          setAmount("");
        }}
      />
      <Field
        label={t("pos.orAmount")}
        className="ltr"
        inputMode="numeric"
        value={amount}
        onChange={(e) => {
          setAmount(e.target.value);
          setWeight("");
        }}
      />
      {milli ? (
        <p>
          <QuantityValue milli={milli} unit={props.product.unit.name_ar} /> —{" "}
          <MoneyValue amount={Math.floor((milli * props.product.sale_price + 500) / 1000)} />
        </p>
      ) : null}
    </Dialog>
  );
}
