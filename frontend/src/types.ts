export interface User {
  id: string;
  username: string;
  display_name: string;
  role: "owner" | "manager" | "cashier" | "stock" | "reports";
  role_label: string;
  language: string;
  theme?: "system" | "light" | "dark";
  discount_limit_permille?: number;
  has_pin: boolean;
  perms: string[];
  is_active: boolean;
}

export interface AppStatus {
  mode: "store" | "reader";
  reader: null | {
    backup_id: string;
    store_name: string;
    data_as_of: string;
    imported_now: boolean;
    path: string;
    last_sequence: number;
  };
  setup_completed: boolean;
  store_name: string;
  app_version: string;
  accepting_writes: boolean;
  allow_negative_stock?: boolean;
  language?: string;
}

export interface Product {
  id: string;
  sku: string;
  name_ar: string;
  unit: { code: string; name_ar: string };
  sale_price: number;
  is_weighed: boolean;
  stock_milli: number;
  reorder_level_milli: number;
  barcodes: string[];
  units: { id: string; code: string; name_ar: string; factor_milli: number; sale_price: number }[];
  product_unit_id?: string | null;
  qty_milli?: number;
  scale?: { mode: string; value: number };
  category_id?: string | null;
  avg_cost_milli?: number;
}

export interface Customer {
  id: string;
  name: string;
  phone: string;
  area: string;
  credit_allowed: boolean;
  credit_limit: number;
  credit_days: number;
  credit_suspended: boolean;
  receivable: number;
  credit: number;
  pending_bank?: number;
  overdue?: number;
  is_overdue?: boolean;
}

/** أرقام الدرج null للكاشير حتى يعدّ النقد (الخادم يحجبها). */
export interface ShiftPreview {
  id: string;
  number: string;
  status: "open" | "closed";
  opened_at: string;
  opened_by: string;
  opened_by_id: string;
  opening_cash: number;
  sales_count: number;
  sales_total: number;
  cash_sales: number | null;
  collections_cash: number | null;
  refunds: number | null;
  expenses: number | null;
  withdrawals: number | null;
  supplier_payments?: number | null;
  credit_sales: number;
  bank_pending: number;
  bank_confirmed: number;
  expected_cash: number | null;
}

export interface Sale {
  id: string;
  number: string;
  status: string;
  total: number;
  posted_at: string;
  posted_by: string;
  customer: { id: string; name: string } | null;
  lines: { name: string; qty_milli: number; unit_price: number; total: number }[];
  payments: { id: string; method: string; amount: number; bank_status: string | null }[];
}

export interface BackupJob {
  id: string;
  status: "running" | "succeeded" | "failed";
  trigger: string;
  destination: string;
  volume_id: string;
  started_at: string;
  finished_at: string | null;
  error: string;
  started_by: string;
  artifact: {
    path: string;
    size_bytes: number;
    last_sequence: number;
    backup_id: string;
    deleted_at?: string | null;
  } | null;
}

export interface BackupSummary {
  backup_id: string;
  store_id: string;
  store_name: string;
  created_at: string;
  app_version: string;
  schema_version: number;
  last_sequence: number;
  size_bytes: number;
  same_store: boolean;
  compatible: boolean;
  current_store: string | null;
}
