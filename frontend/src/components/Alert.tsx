import type { ReactNode } from "react";

type Tone = "success" | "warning" | "danger" | "info";

/** الدلالة لا تعتمد على اللون وحده: العنوان نص صريح، والدور يُعلن للقارئ الآلي. */
export function Alert({
  tone,
  title,
  children,
}: {
  tone: Tone;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="alert" data-tone={tone} role={tone === "danger" ? "alert" : "status"}>
      <p className="alert-title">{title}</p>
      {children}
    </div>
  );
}
