import type { ButtonHTMLAttributes } from "react";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "text" | "danger";
  size?: "sm" | "md" | "lg";
}

export function Button({ variant = "secondary", size = "md", type = "button", ...rest }: Props) {
  return <button className="btn" data-variant={variant} data-size={size} type={type} {...rest} />;
}
