/** عرض سجل العمليات بلغة مقروءة: اسم الإجراء، وتفاصيله كقيم موسومة بدل JSON الخام.
 * النصوص في ar.json/en.json؛ المعرّفات الداخلية (UUID) لا تُعرض؛ الخام متاح للمراجعة الفنية. */
import { dateTime, money, qty } from "./format";
import { t, type MessageKey } from "./i18n";

const ACTIONS: Record<string, MessageKey> = {
  "sale.post": "audit.action.sale.post",
  "sale.reverse": "audit.action.sale.reverse",
  "sale.return": "audit.action.sale.return",
  "sale.supervisor_approval": "audit.action.sale.supervisor_approval",
  "receipt.post": "audit.action.receipt.post",
  "receipt.reverse": "audit.action.receipt.reverse",
  "credit.apply": "audit.action.credit.apply",
  "debt.waive": "audit.action.debt.waive",
  "opening_balance.post": "audit.action.opening_balance.post",
  "shift.open": "audit.action.shift.open",
  "shift.count": "audit.action.shift.count",
  "shift.close": "audit.action.shift.close",
  "cash.out": "audit.action.cash.out",
  "cash.out.reverse": "audit.action.cash.out.reverse",
  "bank.confirm": "audit.action.bank.confirm",
  "bank.duplicate_reference": "audit.action.bank.duplicate_reference",
  "stock.opening": "audit.action.stock.opening",
  "purchase.draft.create": "audit.action.purchase.draft.create",
  "purchase.draft.update": "audit.action.purchase.draft.update",
  "purchase.draft.delete": "audit.action.purchase.draft.delete",
  "purchase.post": "audit.action.purchase.post",
  "purchase.reverse": "audit.action.purchase.reverse",
  "purchase_return.draft.create": "audit.action.purchase_return.draft.create",
  "purchase_return.draft.delete": "audit.action.purchase_return.draft.delete",
  "purchase_return.post": "audit.action.purchase_return.post",
  "supplier.create": "audit.action.supplier.create",
  "supplier.update": "audit.action.supplier.update",
  "supplier_payment.post": "audit.action.supplier_payment.post",
  "customer.create": "audit.action.customer.create",
  "customer.update": "audit.action.customer.update",
  "inventory.count.start": "audit.action.inventory.count.start",
  "inventory.count.post": "audit.action.inventory.count.post",
  "inventory.count.cancel": "audit.action.inventory.count.cancel",
  "inventory.adjustment.draft": "audit.action.inventory.adjustment.draft",
  "inventory.adjustment.delete": "audit.action.inventory.adjustment.delete",
  "adjustment.post": "audit.action.adjustment.post",
  "adjustment.reverse": "audit.action.adjustment.reverse",
  "catalog.product.create": "audit.action.catalog.product.create",
  "catalog.product.update": "audit.action.catalog.product.update",
  "catalog.barcode.add": "audit.action.catalog.barcode.add",
  "catalog.barcode.remove": "audit.action.catalog.barcode.remove",
  "catalog.category.create": "audit.action.catalog.category.create",
  "catalog.unit.create": "audit.action.catalog.unit.create",
  "catalog.unit.price": "audit.action.catalog.unit.price",
  "catalog.import": "audit.action.catalog.import",
  "catalog.reprice.apply": "audit.action.catalog.reprice.apply",
  "catalog.reprice.reverse": "audit.action.catalog.reprice.reverse",
  "catalog.scale.settings": "audit.action.catalog.scale.settings",
  "staff.create": "audit.action.staff.create",
  "staff.update": "audit.action.staff.update",
  "permission.role": "audit.action.permission.role",
  "permission.user": "audit.action.permission.user",
  "role.discount_limit": "audit.action.role.discount_limit",
  "store.settings": "audit.action.store.settings",
  "store.identity": "audit.action.store.identity",
  "store.identity_image": "audit.action.store.identity_image",
  "sound.import": "audit.action.sound.import",
  "sound.update": "audit.action.sound.update",
  "alert.approve": "audit.action.alert.approve",
  "backup.retention": "audit.action.backup.retention",
  "report.export": "audit.action.report.export",
  "license.install": "audit.action.license.install",
};

const FIELDS: Record<string, MessageKey> = {
  number: "audit.field.number",
  used_in: "audit.field.used_in",
  total: "audit.field.total",
  amount: "audit.field.amount",
  cash: "audit.field.cash",
  bank_pending: "audit.field.bank_pending",
  credit: "audit.field.credit",
  credit_used: "audit.field.credit_used",
  discount: "audit.field.discount",
  discount_total: "audit.field.discount_total",
  discount_permille: "audit.field.discount_permille",
  discount_limit_permille: "audit.field.discount_limit_permille",
  debt_before: "audit.field.debt_before",
  debt_added: "audit.field.debt_added",
  debt_after: "audit.field.debt_after",
  credit_limit: "audit.field.credit_limit",
  area: "audit.field.area",
  credit_allowed: "audit.field.credit_allowed",
  credit_suspended: "audit.field.credit_suspended",
  credit_days: "audit.field.credit_days",
  name_before: "audit.field.name_before",
  phone_before: "audit.field.phone_before",
  area_before: "audit.field.area_before",
  note_before: "audit.field.note_before",
  credit_limit_before: "audit.field.credit_limit_before",
  credit_allowed_before: "audit.field.credit_allowed_before",
  credit_suspended_before: "audit.field.credit_suspended_before",
  credit_days_before: "audit.field.credit_days_before",
  opening_cash: "audit.field.opening_cash",
  expected_cash: "audit.field.expected_cash",
  counted_cash: "audit.field.counted_cash",
  difference: "audit.field.difference",
  reason: "audit.field.reason",
  note: "audit.field.note",
  name: "audit.field.name",
  name_latin: "audit.field.name_latin",
  phone: "audit.field.phone",
  address: "audit.field.address",
  welcome_text: "audit.field.welcome_text",
  method: "audit.field.method",
  reference: "audit.field.reference",
  kind: "audit.field.kind",
  category: "audit.field.category",
  mode: "audit.field.mode",
  value: "audit.field.value",
  rounding: "audit.field.rounding",
  qty_milli: "audit.field.qty_milli",
  avg_cost_milli: "audit.field.avg_cost_milli",
  cost_milli: "audit.field.cost_milli",
  allocated: "audit.field.allocated",
  payable: "audit.field.payable",
  reduce_debt: "audit.field.reduce_debt",
  cash_refund: "audit.field.cash_refund",
  customer_credit: "audit.field.customer_credit",
  reverses: "audit.field.reverses",
  approved_by: "audit.field.approved_by",
  role: "audit.field.role",
  limit: "audit.field.limit",
  level: "audit.field.level",
  volume: "audit.field.volume",
  muted: "audit.field.muted",
  code: "audit.field.code",
  state: "audit.field.state",
  language: "audit.field.language",
  receipt_language: "audit.field.receipt_language",
  identity_color: "audit.field.identity_color",
  identity_overlay: "audit.field.identity_overlay",
  created: "audit.field.created",
  skipped: "audit.field.skipped",
  restored: "audit.field.restored",
  count: "audit.field.count",
  daily: "audit.field.daily",
  weekly: "audit.field.weekly",
  monthly: "audit.field.monthly",
  granted: "audit.field.granted",
  permission: "audit.field.permission",
  allow_negative_stock: "audit.field.allow_negative_stock",
  shift_number: "audit.field.shift_number",
  opened_at: "audit.field.opened_at",
  closed_at: "audit.field.closed_at",
  sales_count: "audit.field.sales_count",
  sales_total: "audit.field.sales_total",
  cash_sales: "audit.field.cash_sales",
  collections_cash: "audit.field.collections_cash",
  refunds: "audit.field.refunds",
  expenses: "audit.field.expenses",
  withdrawals: "audit.field.withdrawals",
  credit_sales: "audit.field.credit_sales",
  bank_confirmed: "audit.field.bank_confirmed",
  bank_rejected: "audit.field.bank_rejected",
  as_of: "audit.field.as_of",
  due_date: "audit.field.due_date",
};

const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;
const UUID = /^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$/i;
const MAX_ITEMS = 12;

export function actionLabel(code: string): string {
  const key = ACTIONS[code];
  return key ? t(key) : code;
}

function fieldLabel(key: string): string {
  const label = FIELDS[key];
  return label ? t(label) : key.replace(/_/g, " ");
}

function isHidden(key: string, value: unknown): boolean {
  if (key === "id" || key.endsWith("_id") || key.endsWith("_ids")) return true;
  if (typeof value === "string" && UUID.test(value)) return true; // معرّف داخلي (مثل من اعتمد)
  return value === null || value === undefined || value === "";
}

function formatValue(key: string, value: unknown): string {
  if (typeof value === "boolean") return t(value ? "audit.yes" : "audit.no");
  if (typeof value === "number") {
    if (key.endsWith("_milli")) return qty(value);
    if (key.endsWith("_permille")) return `${(value / 10).toLocaleString("en-US")}%`;
    if (
      /count|created|skipped|restored|lines|rounding|volume|overlay|daily|weekly|monthly|limit$/.test(
        key,
      )
    )
      return value.toLocaleString("en-US");
    return money(value);
  }
  if (typeof value === "string" && ISO_TIME.test(value)) return dateTime(value);
  if (Array.isArray(value)) return `${value.length}`;
  if (typeof value === "object" && value) return `${Object.keys(value).length}`;
  return String(value);
}

/** أزواج (تسمية، قيمة) مقروءة، بحد أقصى ثمانية. */
export function detailPairs(payload: Record<string, unknown>): [string, string][] {
  return Object.entries(payload ?? {})
    .filter(([k, v]) => !isHidden(k, v))
    .slice(0, MAX_ITEMS)
    .map(([k, v]) => [fieldLabel(k), formatValue(k, v)]);
}
