/** مكونات الدفعة 1 الناقصة من وثيقة التصميم القسم 10. الشاشات تستخدمها فقط؛ لا ألوان هنا. */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";
import { formatNumber, t } from "../i18n";
import { Button } from "./Button";
import type { Tone } from "./ui";

/** نقطة حالة مع نص دائماً (القسم 11.5: اللون لا يحمل المعنى وحده). */
export function StatusDot({ tone, label }: { tone: Tone; label: string }) {
  return (
    <span className="status-label" data-tone={tone}>
      <span className="status-dot-mark" aria-hidden />
      {label}
    </span>
  );
}

/** حقل بحث: عادي، أو «باركود» بتركيز دائم وشارة الاختصار (F2). */
export function SearchField(
  props: InputHTMLAttributes<HTMLInputElement> & {
    label: string;
    variant?: "default" | "barcode";
    shortcut?: string;
  },
) {
  const { label, variant = "default", shortcut, ...rest } = props;
  return (
    <div className="search-field" data-variant={variant}>
      <input type="search" aria-label={label} placeholder={label} {...rest} />
      {shortcut && (
        <kbd className="kbd ltr" aria-hidden>
          {shortcut}
        </kbd>
      )}
    </div>
  );
}

export function TextAreaField(
  props: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; error?: string },
) {
  const id = useId();
  const { label, error, ...rest } = props;
  return (
    <div className="field" data-error={error ? "true" : undefined}>
      <label htmlFor={id}>{label}</label>
      <textarea id={id} aria-invalid={!!error} {...rest} />
      {error && (
        <span className="field-error" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

/** خطوات معالج مرقّمة (الإعداد الأول، الاستعادة). */
export function WizardSteps({ steps, current }: { steps: string[]; current: number }) {
  return (
    <ol className="wizard-steps" aria-label={t("kit.steps")}>
      {steps.map((s, i) => (
        <li
          key={s}
          data-state={i < current ? "done" : i === current ? "current" : "todo"}
          aria-current={i === current ? "step" : undefined}
        >
          <span className="wizard-num ltr">{formatNumber(i + 1)}</span>
          <span className="wizard-label">{s}</span>
        </li>
      ))}
    </ol>
  );
}

/** مرحلة تقدم: نص المرحلة + شريط محدد، أو غير محدد إن تعذّر القياس. */
export function ProgressStage({ stage, percent }: { stage: string; percent?: number | null }) {
  const determinate = typeof percent === "number";
  return (
    <div className="progress-stage" role="status" aria-live="polite">
      <span>{stage}</span>
      <div
        className="progress-track"
        role="progressbar"
        aria-label={stage}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={determinate ? Math.round(percent) : undefined}
        data-indeterminate={determinate ? undefined : "true"}
      >
        <div
          className="progress-bar"
          style={
            determinate ? { inlineSize: `${Math.max(0, Math.min(100, percent))}%` } : undefined
          }
        />
      </div>
    </div>
  );
}

/** خطأ مانع بإجراء واحد واضح (مثل «إعادة المحاولة»). */
export function BlockingError(props: {
  title: string;
  body?: string;
  actionLabel: string;
  onAction: () => void;
  secondary?: ReactNode;
}) {
  return (
    <section className="blocking-error" role="alert">
      <h2>{props.title}</h2>
      {props.body && <p>{props.body}</p>}
      <div className="row">
        <Button variant="primary" onClick={props.onAction}>
          {props.actionLabel}
        </Button>
        {props.secondary}
      </div>
    </section>
  );
}

/** تذييل جدول: «عرض 1–25 من 130» وأزرار الصفحات. */
export function TablePager(props: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (p: number) => void;
}) {
  const from = props.total === 0 ? 0 : (props.page - 1) * props.pageSize + 1;
  const to = Math.min(props.total, props.page * props.pageSize);
  const last = Math.max(1, Math.ceil(props.total / props.pageSize));
  return (
    <div className="table-pager">
      <span>
        {t("kit.showing")}{" "}
        <span className="ltr">
          {formatNumber(from)}–{formatNumber(to)}
        </span>{" "}
        {t("kit.of")} <span className="ltr">{formatNumber(props.total)}</span>
      </span>
      <div className="row">
        <Button size="sm" disabled={props.page <= 1} onClick={() => props.onPage(props.page - 1)}>
          {t("kit.prev")}
        </Button>
        <Button
          size="sm"
          disabled={props.page >= last}
          onClick={() => props.onPage(props.page + 1)}
        >
          {t("kit.next")}
        </Button>
      </div>
    </div>
  );
}

// ---------------- Toast ----------------

interface ToastItem {
  id: number;
  tone: Tone;
  text: string;
}

const ToastCtx = createContext<(tone: Tone, text: string) => void>(() => undefined);

export function useToast() {
  return useContext(ToastCtx);
}

function ToastView({
  item,
  onDone,
  ms,
}: {
  item: ToastItem;
  onDone: (id: number) => void;
  ms: number;
}) {
  const [paused, setPaused] = useState(false);
  const left = useRef(ms);
  useEffect(() => {
    if (paused) return;
    const started = Date.now();
    const timer = window.setTimeout(() => onDone(item.id), left.current);
    return () => {
      window.clearTimeout(timer);
      left.current -= Date.now() - started;
    };
  }, [paused, item.id, onDone]);
  return (
    <div
      className="toast"
      data-tone={item.tone}
      role={item.tone === "danger" ? "alert" : "status"}
      tabIndex={0}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <span className="status-dot-mark" aria-hidden />
      <span className="toast-text">{item.text}</span>
      <button
        type="button"
        className="btn"
        data-variant="text"
        data-size="sm"
        aria-label={t("common.close")}
        onClick={() => onDone(item.id)}
      >
        ×
      </button>
    </div>
  );
}

/** رسائل عابرة 5–8 ثوانٍ (الافتراضي 6)، تتوقف عند التحويم أو التركيز، وأقصاها 3 معاً. */
export function ToastProvider({ children, ms = 6000 }: { children: ReactNode; ms?: number }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const seq = useRef(0);
  const push = useCallback((tone: Tone, text: string) => {
    seq.current += 1;
    const id = seq.current;
    setItems((cur) => [...cur.slice(-2), { id, tone, text }]);
  }, []);
  const done = useCallback((id: number) => setItems((cur) => cur.filter((x) => x.id !== id)), []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toast-stack" aria-live="polite">
        {items.map((it) => (
          <ToastView key={it.id} item={it} onDone={done} ms={ms} />
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
