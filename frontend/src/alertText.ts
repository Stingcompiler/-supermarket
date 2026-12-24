/** نص التنبيه وتفاصيله ورابطه ودرجته اللونية؛ مشتركة بين صفحة التنبيهات وقائمة الجرس. */
import type { AlertItem } from "./alerts";
import type { Tone } from "./components/ui";
import { dateTime, money, qty } from "./format";
import { t } from "./i18n";

export const LEVEL_TONE: Record<AlertItem["level"], Tone> = {
  blocking: "danger",
  approval: "warning",
  follow_up: "info",
  info: "neutral",
};

const n = (v: unknown) => (typeof v === "number" ? v : 0);
const s = (v: unknown) => (typeof v === "string" ? v : "");

/** سطر التفاصيل بحسب القاعدة؛ القيم من الخادم ولا يُعاد حسابها. */
export function describe(a: AlertItem): string {
  const d = a.detail;
  switch (a.rule) {
    case "low_stock":
      return `${t("alerts.d.stock")} ${qty(n(d.qty_milli))} ${s(d.unit)} · ${t("alerts.d.reorder")} ${qty(n(d.reorder_level_milli))}`;
    case "debt_due":
      return `${t("alerts.d.overdue")} ${money(n(d.overdue))}`;
    case "backup_late":
      return d.last_backup_at
        ? `${t("alerts.d.lastBackup")} ${dateTime(s(d.last_backup_at))}`
        : t("nav.noBackup");
    case "backup_failed":
      return s(d.error);
    case "backup_done":
      return s(d.destination);
    case "shift_variance":
      return `${t("alerts.d.difference")} ${money(n(d.difference))} — ${s(d.reason)}`;
    case "credit_over_limit":
      return `${s(d.number)} · ${t("alerts.d.debtAfter")} ${money(n(d.debt_after))} / ${money(n(d.credit_limit))} · ${t("alerts.d.approvedBy")} ${s(d.approved_by)}`;
    case "below_cost":
      return `${s(d.number)} · ${t("alerts.d.loss")} ${money(n(d.loss))}`;
    case "disk_low":
      return `${t("alerts.d.freeMb")} ${n(d.free_mb)} MB`;
    case "reader_data_age":
      return d.data_as_of ? `${t("reader.asOf")} ${dateTime(s(d.data_as_of))}` : "";
    default:
      return "";
  }
}

export function linkFor(a: AlertItem): string | null {
  const d = a.detail;
  switch (a.rule) {
    case "low_stock":
    case "below_cost":
      return `/products/${s(d.product_id)}`;
    case "debt_due":
      return `/customers/${s(d.customer_id)}`;
    case "shift_variance":
      return "/shift";
    case "credit_over_limit":
      return `/sales/${s(d.sale_id)}`;
    case "backup_late":
    case "backup_failed":
    case "backup_done":
      return "/backup";
    default:
      return null;
  }
}
