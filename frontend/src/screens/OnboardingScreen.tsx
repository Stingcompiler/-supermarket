import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { SearchField, WizardSteps } from "../components/kit";
import { AppShell } from "../components/Shell";
import { StatusBadge } from "../components/ui";
import { get, HttpError, put } from "../http";
import { t, type MessageKey } from "../i18n";
import { isSupervisor, useSession } from "../session";
import type { Product } from "../types";
import { PrintTestCard } from "./PrintTestCard";

export type StepState = "done" | "skipped" | "todo";
export interface Onboarding {
  steps: Record<string, StepState>;
  remaining: number;
}

const STEPS = ["license", "import", "devices", "staff", "backup", "trial"] as const;
type StepKey = (typeof STEPS)[number];

const LINKS: Partial<Record<StepKey, { to: string; label: MessageKey }[]>> = {
  license: [{ to: "/settings/license", label: "onb.openLicense" }],
  import: [
    { to: "/products/import", label: "onb.openImport" },
    { to: "/products", label: "onb.openProducts" },
  ],
  staff: [{ to: "/staff", label: "onb.openStaff" }],
  backup: [{ to: "/backup", label: "onb.openBackup" }],
  trial: [
    { to: "/pos", label: "onb.openPos" },
    { to: "/sales", label: "onb.openSales" },
    { to: "/reader/open", label: "onb.openReader" },
  ],
};

/** اختبار الباركود: يقرأ الصنف من الخادم ولا يغيّر شيئاً. */
function BarcodeTest() {
  const [code, setCode] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const check = async () => {
    if (!code.trim()) return;
    try {
      const p = await get<Product>(`/api/products/barcode/${encodeURIComponent(code.trim())}/`);
      setResult({ ok: true, text: p.name_ar });
    } catch (err) {
      setResult({
        ok: false,
        text:
          err instanceof HttpError && err.status === 404 ? t("pos.unknownBarcode") : String(err),
      });
    }
  };
  return (
    <div className="stack">
      <SearchField
        label={t("onb.scanHere")}
        variant="barcode"
        value={code}
        onChange={(e) => setCode(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") void check();
        }}
      />
      {result && (
        <StatusBadge tone={result.ok ? "success" : "warning"}>
          {result.ok ? `${t("onb.found")}: ${result.text}` : result.text}
        </StatusBadge>
      )}
    </div>
  );
}

function StepCard(props: {
  step: StepKey;
  index: number;
  state: StepState;
  editable: boolean;
  onSet: (s: StepState) => void;
  children?: ReactNode;
}) {
  return (
    <section className="card stack" data-state={props.state}>
      <div className="row">
        <h2 className="card-title">
          <span className="ltr">{props.index}</span>. {t(`setup.step.${props.step}` as MessageKey)}
        </h2>
        <StatusBadge
          tone={props.state === "done" ? "success" : props.state === "skipped" ? "neutral" : "info"}
        >
          {t(`onb.state.${props.state}` as MessageKey)}
        </StatusBadge>
      </div>
      <p>{t(`onb.body.${props.step}` as MessageKey)}</p>
      {props.children}
      <div className="row">
        {(LINKS[props.step] ?? []).map((l) => (
          <Link key={l.to} className="btn" data-variant="secondary" to={l.to}>
            {t(l.label)}
          </Link>
        ))}
      </div>
      {props.editable && (
        <div className="row-end">
          {props.state !== "done" && (
            <Button variant="primary" onClick={() => props.onSet("done")}>
              {t("onb.markDone")}
            </Button>
          )}
          {props.state === "todo" && (
            <Button variant="text" onClick={() => props.onSet("skipped")}>
              {t("onb.skip")}
            </Button>
          )}
          {props.state !== "todo" && (
            <Button variant="text" onClick={() => props.onSet("todo")}>
              {t("onb.reopen")}
            </Button>
          )}
        </div>
      )}
    </section>
  );
}

/** متابعة الإعداد الأول: الخطوات 5–10. لا تُنشئ بيانات تجريبية؛ كل خطوة تفتح الشاشة الحقيقية. */
export function OnboardingScreen() {
  const { user, readOnly } = useSession();
  const [data, setData] = useState<Onboarding | null>(null);
  const editable = !readOnly && isSupervisor(user);

  useEffect(() => {
    get<Onboarding>("/api/setup/onboarding/")
      .then(setData)
      .catch(() => setData(null));
  }, []);

  const set = async (step: StepKey, state: StepState) => {
    setData(await put<Onboarding>("/api/setup/onboarding/", { step, state }));
  };

  const rail = [
    t("setup.step.mode"),
    t("setup.step.store"),
    t("setup.step.owner"),
    t("setup.step.phrase"),
    ...STEPS.map((s) => t(`setup.step.${s}` as MessageKey)),
  ];
  const firstTodo = data ? STEPS.findIndex((s) => data.steps[s] === "todo") : 0;
  const current = firstTodo === -1 ? rail.length : 4 + firstTodo;

  return (
    <AppShell title={t("onb.title")}>
      <WizardSteps steps={rail} current={current} />
      {data && data.remaining === 0 ? (
        <Alert tone="success" title={t("onb.allDone")} />
      ) : (
        <Alert tone="info" title={t("onb.intro")} />
      )}
      {data &&
        STEPS.map((s, i) => (
          <StepCard
            key={s}
            step={s}
            index={i + 5}
            state={data.steps[s]}
            editable={editable}
            onSet={(state) => void set(s, state)}
          >
            {s === "devices" && (
              <>
                <BarcodeTest />
                <PrintTestCard />
              </>
            )}
          </StepCard>
        ))}
    </AppShell>
  );
}
