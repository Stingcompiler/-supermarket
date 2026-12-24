/** المكونات المشتركة (وثيقة التصميم القسم 10). الشاشات تستخدمها فقط؛ لا ألوان داخل الشاشات. */
import {
  useEffect,
  useId,
  useRef,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";
import { money, qty } from "../format";
import { t } from "../i18n";
import { useOptionalSession } from "../session";

export function MoneyValue({ amount, big = false }: { amount: number; big?: boolean }) {
  return (
    <span className={big ? "money money-big ltr" : "money ltr"}>
      {money(amount)} <span className="currency">{t("money.currency")}</span>
    </span>
  );
}

export function QuantityValue({ milli, unit }: { milli: number; unit?: string }) {
  return (
    <span className="qty">
      <span className="ltr">{qty(milli)}</span>
      {unit ? ` ${unit}` : ""}
    </span>
  );
}

export type Tone = "success" | "warning" | "danger" | "neutral" | "info";

export function StatusBadge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span className="badge" data-tone={tone}>
      <span className="badge-dot" aria-hidden />
      {children}
    </span>
  );
}

export function MetricCard(props: {
  label: string;
  value: ReactNode;
  note: string;
  tone?: "warning";
  action?: ReactNode;
}) {
  return (
    <div className="metric" data-tone={props.tone ?? "normal"}>
      <div className="metric-label">{props.label}</div>
      <div className="metric-value money-fit">{props.value}</div>
      <div className="metric-note">{props.note}</div>
      {props.action}
    </div>
  );
}

export function EmptyState({
  title,
  body,
  action,
}: {
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <p className="empty-title">{title}</p>
      <p className="empty-body">{body}</p>
      {action}
    </div>
  );
}

export function Field(
  props: InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string; hint?: string },
) {
  const id = useId();
  const { label, error, hint, ...rest } = props;
  return (
    <div className="field" data-error={error ? "true" : undefined}>
      <label htmlFor={id}>{label}</label>
      <input id={id} aria-invalid={!!error} {...rest} />
      {hint && !error && <span className="field-hint">{hint}</span>}
      {error && (
        <span className="field-error" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

export function SelectField(
  props: SelectHTMLAttributes<HTMLSelectElement> & { label: string; children: ReactNode },
) {
  const id = useId();
  const { label, children, ...rest } = props;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} {...rest}>
        {children}
      </select>
    </div>
  );
}

export function BigAmountInput(props: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  autoFocus?: boolean;
  disabled?: boolean;
  error?: string;
}) {
  const id = useId();
  return (
    <div className="field big-amount" data-error={props.error ? "true" : undefined}>
      <label htmlFor={id}>{props.label}</label>
      <input
        id={id}
        className="ltr"
        inputMode="numeric"
        autoComplete="off"
        value={props.value}
        autoFocus={props.autoFocus}
        disabled={props.disabled}
        onChange={(e) => props.onChange(e.target.value)}
      />
      {props.error && (
        <span className="field-error" role="alert">
          {props.error}
        </span>
      )}
    </div>
  );
}

/** نافذة تحصر التركيز وتعيده لمصدرها؛ Escape يغلق ما لم يكن هناك حفظ جارٍ. */
export function Dialog(props: {
  title: string;
  onClose: () => void;
  busy?: boolean;
  children: ReactNode;
  footer?: ReactNode;
  tone?: "danger" | "warning";
  wide?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const { onClose, busy } = props;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const first = ref.current?.querySelector<HTMLElement>(
      "input, select, textarea, button:not([data-close])",
    );
    first?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) {
        e.preventDefault();
        onClose();
      }
      if (e.key === "Tab" && ref.current) {
        const items = ref.current.querySelectorAll<HTMLElement>(
          "input, select, textarea, button, [tabindex]:not([tabindex='-1'])",
        );
        if (!items.length) return;
        const firstEl = items[0];
        const lastEl = items[items.length - 1];
        if (e.shiftKey && document.activeElement === firstEl) {
          e.preventDefault();
          lastEl.focus();
        } else if (!e.shiftKey && document.activeElement === lastEl) {
          e.preventDefault();
          firstEl.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [onClose, busy]);
  return (
    <div className="dialog-backdrop">
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label={props.title}
        ref={ref}
        data-tone={props.tone}
        data-wide={props.wide ? "true" : undefined}
      >
        <div className="dialog-head">
          <h2>{props.title}</h2>
          <button
            type="button"
            className="btn"
            data-variant="text"
            data-close
            onClick={onClose}
            disabled={busy}
            aria-label={t("common.close")}
          >
            ×
          </button>
        </div>
        <div className="dialog-body">{props.children}</div>
        {props.footer && <div className="dialog-foot">{props.footer}</div>}
      </div>
    </div>
  );
}

export function InlineError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p className="inline-error" role="alert">
      {message}
    </p>
  );
}

/** أسلوب البوستر (وثيقة التصميم 7.2): توهج، كلمة «رفّ» كبيرة خافتة وأخرى صغيرة بلون التوكيد،
 * حبيبات، شكل ✱، ونص دقيق في الأركان الأربعة (الإصدار، الاسم اللاتيني، الأوفلاين، التوقيع). */
export function PosterBackground({ children }: { children: ReactNode }) {
  const session = useOptionalSession();
  const version = session?.status?.app_version;
  return (
    <div className="poster">
      <div className="poster-glow" aria-hidden />
      <div className="poster-glow poster-glow-2" aria-hidden />
      <div className="poster-grain" aria-hidden />
      <div className="poster-word" aria-hidden>
        {t("app.shortName")}
      </div>
      <div className="poster-word-small" aria-hidden>
        {t("app.shortName")}
      </div>
      <div className="poster-star" aria-hidden>
        ✱
      </div>
      <div className="poster-content">{children}</div>
      <div className="poster-corner poster-corner-top poster-corner-start ltr">
        {version ? `v${version}` : ""}
      </div>
      <div className="poster-corner poster-corner-top poster-corner-end ltr">
        {t("app.latinName")}
      </div>
      <div className="poster-corner poster-corner-start">{t("app.offline")}</div>
      <div className="poster-corner poster-corner-end">{t("app.signature")}</div>
    </div>
  );
}

export function DataTable(props: {
  columns: { key: string; label: string; align?: "end" }[];
  rows: { id: string; cells: Record<string, ReactNode>; tone?: Tone; onClick?: () => void }[];
  empty: string;
  footer?: ReactNode;
}) {
  if (!props.rows.length) return <p className="table-empty">{props.empty}</p>;
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            {props.columns.map((c) => (
              <th key={c.key} data-align={c.align}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {props.rows.map((r) => (
            <tr
              key={r.id}
              data-tone={r.tone}
              data-clickable={r.onClick ? "true" : undefined}
              onClick={r.onClick}
              tabIndex={r.onClick ? 0 : undefined}
              onKeyDown={(e) => {
                if (r.onClick && e.key === "Enter") r.onClick();
              }}
            >
              {props.columns.map((c) => (
                <td key={c.key} data-align={c.align}>
                  {r.cells[c.key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {props.footer && <div className="table-foot">{props.footer}</div>}
    </div>
  );
}

export function FilterPills<T extends string>(props: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <div className="pills" role="tablist">
      {props.options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="tab"
          aria-selected={props.value === o.value}
          className="pill"
          data-active={props.value === o.value ? "true" : undefined}
          onClick={() => props.onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
