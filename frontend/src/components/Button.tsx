import type { ButtonHTMLAttributes } from "react";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "text" | "danger";
  size?: "sm" | "md" | "lg"; // 38 / 44 / 52 (وثيقة التصميم 10)
  loading?: boolean; // معطّل أثناء التحميل فلا يتكرر الإجراء
}

export function Button({
  variant = "secondary",
  size = "md",
  type = "button",
  loading = false,
  disabled,
  children,
  ...rest
}: Props) {
  return (
    <button
      className="btn"
      data-variant={variant}
      data-size={size}
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading && <span className="btn-spinner" aria-hidden />}
      {children}
    </button>
  );
}
