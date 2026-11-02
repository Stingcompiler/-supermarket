/** عرض سجل العمليات بلغة مقروءة: اسم الإجراء، وتفاصيله كقيم موسومة بدل JSON الخام.
 * المعرّفات الداخلية (UUID) لا تُعرض؛ الخام متاح للمراجعة الفنية. */
import { dateTime, money, qty } from "./format";
import { getLang } from "./i18n";

type Pair = [ar: string, en: string];

const ACTIONS: Record<string, Pair> = {
  "sale.post": ["بيع", "Sale"],
  "sale.reverse": ["عكس فاتورة", "Invoice reversed"],
  "sale.return": ["مرتجع مبيعات", "Sales return"],
  "sale.supervisor_approval": ["اعتماد مشرف في بيع", "Supervisor approval on a sale"],
  "receipt.post": ["سند قبض", "Payment received"],
  "receipt.reverse": ["عكس سند قبض", "Payment reversed"],
  "credit.apply": ["تطبيق رصيد مقدم", "Customer credit applied"],
  "debt.waive": ["إعفاء من دين", "Debt written off"],
  "opening_balance.post": ["رصيد افتتاحي", "Opening balance"],
  "shift.open": ["فتح وردية", "Shift opened"],
  "shift.close": ["إغلاق وردية", "Shift closed"],
  "cash.out": ["مصروف أو سحب", "Expense or withdrawal"],
  "cash.out.reverse": ["عكس مصروف أو سحب", "Expense or withdrawal reversed"],
  "bank.confirm": ["قرار تحويل بنكك", "Bankak transfer decision"],
  "stock.opening": ["رصيد مخزون افتتاحي", "Opening stock"],
  "purchase.draft.create": ["مسودة شراء جديدة", "Purchase draft created"],
  "purchase.draft.update": ["تعديل مسودة شراء", "Purchase draft edited"],
  "purchase.draft.delete": ["حذف مسودة شراء", "Purchase draft deleted"],
  "purchase.post": ["اعتماد شراء", "Purchase posted"],
  "purchase.reverse": ["عكس شراء", "Purchase reversed"],
  "purchase_return.draft.create": ["مسودة مرتجع شراء", "Purchase return draft"],
  "purchase_return.draft.delete": ["حذف مسودة مرتجع شراء", "Purchase return draft deleted"],
  "purchase_return.post": ["اعتماد مرتجع شراء", "Purchase return posted"],
  "supplier.create": ["مورد جديد", "Supplier added"],
  "supplier.update": ["تعديل مورد", "Supplier edited"],
  "supplier_payment.post": ["دفعة لمورد", "Supplier payment"],
  "customer.create": ["عميل جديد", "Customer added"],
  "customer.update": ["تعديل عميل", "Customer edited"],
  "inventory.count.start": ["بدء جرد", "Stock count started"],
  "inventory.count.post": ["اعتماد جرد", "Stock count posted"],
  "inventory.count.cancel": ["إلغاء جرد", "Stock count cancelled"],
  "inventory.adjustment.draft": ["مسودة تسوية مخزون", "Stock adjustment draft"],
  "inventory.adjustment.delete": ["حذف مسودة تسوية", "Adjustment draft deleted"],
  "adjustment.post": ["اعتماد تسوية مخزون", "Stock adjustment posted"],
  "adjustment.reverse": ["عكس تسوية مخزون", "Stock adjustment reversed"],
  "catalog.product.create": ["صنف جديد", "Product added"],
  "catalog.product.update": ["تعديل صنف", "Product edited"],
  "catalog.barcode.add": ["إضافة باركود", "Barcode added"],
  "catalog.barcode.remove": ["حذف باركود", "Barcode removed"],
  "catalog.category.create": ["فئة جديدة", "Category added"],
  "catalog.unit.create": ["وحدة بيع جديدة", "Sale unit added"],
  "catalog.unit.price": ["سعر وحدة بيع", "Sale unit price"],
  "catalog.import": ["استيراد أصناف", "Products imported"],
  "catalog.reprice.apply": ["إعادة تسعير جمعي", "Bulk repricing"],
  "catalog.reprice.reverse": ["عكس إعادة تسعير", "Bulk repricing reversed"],
  "catalog.scale.settings": ["إعدادات باركود الموازين", "Scale barcode settings"],
  "staff.create": ["موظف جديد", "Staff member added"],
  "staff.update": ["تعديل موظف", "Staff member edited"],
  "permission.role": ["صلاحية دور", "Role permission"],
  "permission.user": ["صلاحية موظف", "Staff permission"],
  "role.discount_limit": ["حد خصم دور", "Role discount limit"],
  "store.settings": ["إعدادات المتجر", "Store settings"],
  "store.identity": ["هوية المتجر", "Store identity"],
  "store.identity_image": ["صورة الهوية", "Identity image"],
  "sound.import": ["استيراد صوت", "Sound imported"],
  "sound.update": ["تعديل صوت", "Sound changed"],
  "alert.approve": ["موافقة على تنبيه", "Alert approved"],
  "backup.retention": ["سياسة الاحتفاظ بالنسخ", "Backup retention policy"],
  "report.export": ["تصدير تقرير", "Report exported"],
  "license.install": ["تثبيت ترخيص", "License installed"],
};

const FIELDS: Record<string, Pair> = {
  number: ["الرقم", "Number"],
  total: ["الإجمالي", "Total"],
  amount: ["المبلغ", "Amount"],
  cash: ["نقداً", "Cash"],
  bank_pending: ["بنكك معلّق", "Bankak pending"],
  credit: ["آجل", "On account"],
  credit_used: ["من الرصيد المقدم", "From customer credit"],
  discount: ["الخصم", "Discount"],
  discount_total: ["الخصم", "Discount"],
  discount_permille: ["نسبة الخصم", "Discount rate"],
  discount_limit_permille: ["حد الخصم", "Discount limit"],
  debt_before: ["الدين قبل", "Debt before"],
  debt_added: ["أُضيف للدين", "Added to debt"],
  debt_after: ["الدين بعد", "Debt after"],
  credit_limit: ["السقف", "Credit limit"],
  opening_cash: ["الرصيد الافتتاحي", "Opening cash"],
  expected_cash: ["النقد المتوقع", "Expected cash"],
  counted_cash: ["المعدود", "Counted"],
  difference: ["الفرق", "Difference"],
  reason: ["السبب", "Reason"],
  note: ["ملاحظة", "Note"],
  name: ["الاسم", "Name"],
  name_latin: ["الاسم اللاتيني", "Latin name"],
  phone: ["الهاتف", "Phone"],
  address: ["العنوان", "Address"],
  welcome_text: ["الترحيب", "Welcome text"],
  method: ["الوسيلة", "Method"],
  reference: ["المرجع", "Reference"],
  kind: ["النوع", "Type"],
  category: ["البند", "Category"],
  mode: ["الطريقة", "Mode"],
  value: ["القيمة", "Value"],
  rounding: ["التقريب", "Rounding"],
  qty_milli: ["الكمية", "Quantity"],
  avg_cost_milli: ["متوسط التكلفة", "Average cost"],
  cost_milli: ["التكلفة", "Cost"],
  allocated: ["خُصص للديون", "Allocated to debts"],
  payable: ["المستحق للمورد", "Owed to supplier"],
  reduce_debt: ["خُفض من الدين", "Debt reduced"],
  cash_refund: ["رُد نقداً", "Cash refunded"],
  customer_credit: ["رصيد مقدم", "Customer credit"],
  reverses: ["يعكس", "Reverses"],
  approved_by: ["اعتمده", "Approved by"],
  role: ["الدور", "Role"],
  limit: ["الحد", "Limit"],
  level: ["الدرجة", "Level"],
  volume: ["المستوى", "Volume"],
  muted: ["مكتوم", "Muted"],
  code: ["الرمز", "Code"],
  state: ["الحالة", "State"],
  language: ["اللغة", "Language"],
  receipt_language: ["لغة الإيصال", "Receipt language"],
  identity_color: ["اللون", "Colour"],
  identity_overlay: ["طبقة التباين", "Contrast overlay"],
  created: ["أُنشئ", "Created"],
  skipped: ["تُخطّي", "Skipped"],
  restored: ["أُعيد", "Restored"],
  count: ["العدد", "Count"],
  daily: ["يومية", "Daily"],
  weekly: ["أسبوعية", "Weekly"],
  monthly: ["شهرية", "Monthly"],
  granted: ["ممنوحة", "Granted"],
  permission: ["الصلاحية", "Permission"],
  allow_negative_stock: ["السماح بالرصيد السالب", "Allow negative stock"],
  shift_number: ["الوردية", "Shift"],
  opened_at: ["فُتحت", "Opened"],
  closed_at: ["أُغلقت", "Closed"],
  sales_count: ["عدد الفواتير", "Invoices"],
  sales_total: ["المبيعات", "Sales"],
  cash_sales: ["مبيعات نقدية", "Cash sales"],
  collections_cash: ["تحصيل نقدي", "Cash collections"],
  refunds: ["ردود نقدية", "Refunds"],
  expenses: ["مصروفات", "Expenses"],
  withdrawals: ["سحب", "Withdrawals"],
  credit_sales: ["مبيعات آجلة", "Credit sales"],
  bank_confirmed: ["بنكك مؤكد", "Bankak confirmed"],
  bank_rejected: ["بنكك مرفوض", "Bankak rejected"],
  as_of: ["التاريخ", "Date"],
  due_date: ["الاستحقاق", "Due date"],
};

const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;
const UUID = /^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$/i;
const MAX_ITEMS = 12;

function pick(pair: Pair): string {
  return getLang() === "en" ? pair[1] : pair[0];
}

export function actionLabel(code: string): string {
  const pair = ACTIONS[code];
  return pair ? pick(pair) : code;
}

function fieldLabel(key: string): string {
  const pair = FIELDS[key];
  return pair ? pick(pair) : key.replace(/_/g, " ");
}

function isHidden(key: string, value: unknown): boolean {
  if (key === "id" || key.endsWith("_id") || key.endsWith("_ids")) return true;
  if (typeof value === "string" && UUID.test(value)) return true; // معرّف داخلي (مثل من اعتمد)
  return value === null || value === undefined || value === "";
}

function formatValue(key: string, value: unknown): string {
  const yesNo = getLang() === "en" ? ["Yes", "No"] : ["نعم", "لا"];
  if (typeof value === "boolean") return value ? yesNo[0] : yesNo[1];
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
