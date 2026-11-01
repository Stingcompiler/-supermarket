import type { ButtonHTMLAttributes } from "react";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary";
}

export function Button({ variant = "secondary", type = "button", ...rest }: Props) {
  return <button className="btn" data-variant={variant} type={type} {...rest} />;
}
