import { useState, type ReactNode } from "react";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import {
  BlockingError,
  ProgressStage,
  SearchField,
  StatusDot,
  TablePager,
  TextAreaField,
  useToast,
  WizardSteps,
} from "../components/kit";
import { AppShell } from "../components/Shell";
import {
  BigAmountInput,
  DataTable,
  Dialog,
  EmptyState,
  Field,
  FilterPills,
  InlineError,
  MetricCard,
  MoneyValue,
  QuantityValue,
  SelectField,
  StatusBadge,
  type Tone,
} from "../components/ui";
import { t, type MessageKey } from "../i18n";

const TONES: Tone[] = ["success", "warning", "danger", "info", "neutral"];
const COLOR_TOKENS = [
  "canvas",
  "surface",
  "surface-subtle",
  "border",
  "text-primary",
  "text-secondary",
  "text-muted",
  "primary",
  "primary-soft",
  "primary-ink",
  "success-bg",
  "success-ink",
  "warning-bg",
  "warning-ink",
  "danger-bg",
  "danger-ink",
  "danger-text",
];

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card stack">
      <h2 className="card-title">{title}</h2>
      {children}
    </section>
  );
}

function Labeled({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="stack">
      <span className="kit-label">{label}</span>
      {children}
    </div>
  );
}

/** ورقة الرموز والمكونات (الدفعة 1 من المرحلة 7) لمراجعة المالك. بيانات عيّنة معلَّمة صراحة. */
export function ComponentSheet() {
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [dir, setDir] = useState<"rtl" | "ltr">("rtl");
  const [pill, setPill] = useState("all");
  const [page, setPage] = useState(1);
  const [dialog, setDialog] = useState(false);
  const [amount, setAmount] = useState("12500");
  const toast = useToast();

  return (
    <AppShell title={t("kit.title")}>
      <div className="kit-sheet">
        <Alert tone="info" title={t("kit.intro")} />
        <div className="card row">
          <span className="field-label">{t("kit.previewTheme")}</span>
          <FilterPills
            value={theme}
            onChange={setTheme}
            options={[
              { value: "light", label: t("prefs.theme.light") },
              { value: "dark", label: t("prefs.theme.dark") },
            ]}
          />
          <span className="field-label">{t("kit.previewDir")}</span>
          <FilterPills
            value={dir}
            onChange={setDir}
            options={[
              { value: "rtl", label: "RTL" },
              { value: "ltr", label: "LTR" },
            ]}
          />
          <span className="kit-sample">{t("kit.sampleNote")}</span>
        </div>

        <div className="kit-preview" data-theme={theme} dir={dir}>
          <Section title={t("kit.colors")}>
            <div className="kit-grid">
              {COLOR_TOKENS.map((c) => (
                <div key={c} className="kit-swatch">
                  <span className="kit-swatch-chip" style={{ background: `var(--${c})` }} />
                  <span className="kit-label ltr">--{c}</span>
                </div>
              ))}
            </div>
          </Section>

          <Section title={t("kit.type")}>
            <p className="kit-type" data-level="page">
              {t("kit.typePage")} · 22/30
            </p>
            <p className="kit-type" data-level="section">
              {t("kit.typeSection")} · 15/22
            </p>
            <p className="kit-type" data-level="body">
              {t("kit.typeBody")} · 14/22
            </p>
            <p className="kit-type" data-level="small">
              {t("kit.typeSmall")} · 12/18
            </p>
          </Section>

          <Section title={t("kit.buttons")}>
            {(["primary", "secondary", "text", "danger"] as const).map((v) => (
              <div key={v} className="kit-grid">
                <span className="kit-label ltr">{v}</span>
                {(["sm", "md", "lg"] as const).map((s) => (
                  <Button key={s} variant={v} size={s}>
                    {t("kit.action")} <span className="ltr">{s}</span>
                  </Button>
                ))}
                <Button variant={v} disabled>
                  {t("kit.disabled")}
                </Button>
                <Button variant={v} loading>
                  {t("kit.loading")}
                </Button>
              </div>
            ))}
            <p className="hint">{t("kit.stateHint")}</p>
          </Section>

          <Section title={t("kit.fields")}>
            <div className="grid-4">
              <Field label={t("kit.fieldNormal")} placeholder={t("kit.placeholder")} />
              <Field label={t("kit.fieldHint")} hint={t("kit.hintText")} />
              <Field label={t("kit.fieldError")} error={t("kit.errorText")} defaultValue="abc" />
              <Field label={t("kit.disabled")} disabled defaultValue={t("kit.placeholder")} />
              <SelectField label={t("kit.select")}>
                <option>{t("kit.option")} 1</option>
                <option>{t("kit.option")} 2</option>
              </SelectField>
            </div>
            <TextAreaField label={t("kit.textarea")} />
            <BigAmountInput label={t("kit.bigAmount")} value={amount} onChange={setAmount} />
            <Labeled label={t("kit.search")}>
              <SearchField label={t("kit.searchPlaceholder")} />
            </Labeled>
            <Labeled label={t("kit.barcode")}>
              <SearchField label={t("kit.barcodePlaceholder")} variant="barcode" shortcut="F2" />
            </Labeled>
            <InlineError message={t("kit.inlineError")} />
          </Section>

          <Section title={t("kit.status")}>
            <div className="kit-grid">
              {TONES.map((tone) => (
                <StatusBadge key={tone} tone={tone}>
                  {t(`kit.tone.${tone}` as MessageKey)}
                </StatusBadge>
              ))}
            </div>
            <div className="kit-grid">
              {TONES.map((tone) => (
                <StatusDot key={tone} tone={tone} label={t(`kit.tone.${tone}` as MessageKey)} />
              ))}
            </div>
            {(["success", "warning", "danger", "info"] as const).map((tone) => (
              <Alert key={tone} tone={tone} title={t(`kit.alert.${tone}` as MessageKey)} />
            ))}
            <BlockingError
              title={t("kit.blockingTitle")}
              body={t("kit.blockingBody")}
              actionLabel={t("common.retry")}
              onAction={() => toast("info", t("kit.clicked"))}
            />
          </Section>

          <Section title={t("kit.values")}>
            <div className="kit-grid">
              <Labeled label={t("kit.money")}>
                <MoneyValue amount={12500} />
              </Labeled>
              <Labeled label={t("kit.moneyNegative")}>
                <MoneyValue amount={-1500} />
              </Labeled>
              <Labeled label={t("kit.qty")}>
                <QuantityValue milli={2750} unit={t("kit.unitKg")} />
              </Labeled>
            </div>
            <div className="metrics">
              <MetricCard
                label={t("kit.metric")}
                value={<MoneyValue amount={185400} big />}
                note={t("kit.metricNote")}
              />
              <MetricCard
                label={t("kit.metricWarn")}
                value={<MoneyValue amount={42000} big />}
                note={t("kit.metricNoteAsOf")}
                tone="warning"
              />
              <div style={{ maxWidth: 170 }}>
                <MetricCard
                  label={t("kit.metricNarrow")}
                  value={<MoneyValue amount={1234567890} big />}
                  note={t("kit.metricNarrowNote")}
                />
              </div>
            </div>
          </Section>

          <Section title={t("kit.navigation")}>
            <FilterPills
              value={pill}
              onChange={setPill}
              options={[
                { value: "all", label: t("alerts.f.all") },
                { value: "active", label: t("alerts.f.active") },
                { value: "resolved", label: t("alerts.f.resolved") },
              ]}
            />
            <WizardSteps
              steps={[t("kit.step1"), t("kit.step2"), t("kit.step3"), t("kit.step4")]}
              current={1}
            />
            <ProgressStage stage={t("kit.progressKnown")} percent={60} />
            <ProgressStage stage={t("kit.progressUnknown")} percent={null} />
          </Section>

          <Section title={t("kit.table")}>
            <DataTable
              empty="—"
              columns={[
                { key: "name", label: t("kit.colName") },
                { key: "status", label: t("kit.colStatus") },
                { key: "amount", label: t("kit.colAmount"), align: "end" },
              ]}
              rows={[
                {
                  id: "1",
                  cells: {
                    name: t("kit.rowA"),
                    status: <StatusBadge tone="success">{t("kit.tone.success")}</StatusBadge>,
                    amount: <MoneyValue amount={4500} />,
                  },
                },
                {
                  id: "2",
                  tone: "warning",
                  cells: {
                    name: t("kit.rowB"),
                    status: <StatusBadge tone="warning">{t("kit.tone.warning")}</StatusBadge>,
                    amount: <MoneyValue amount={3000} />,
                  },
                },
                {
                  id: "t",
                  tone: "info",
                  cells: {
                    name: <strong>{t("reports.total")}</strong>,
                    status: "",
                    amount: (
                      <strong>
                        <MoneyValue amount={7500} />
                      </strong>
                    ),
                  },
                },
              ]}
              footer={<TablePager page={page} pageSize={25} total={130} onPage={setPage} />}
            />
            <EmptyState title={t("kit.emptyTitle")} body={t("kit.emptyBody")} />
          </Section>

          <Section title={t("kit.overlays")}>
            <div className="kit-grid">
              <Button onClick={() => setDialog(true)}>{t("kit.openDialog")}</Button>
              {TONES.slice(0, 4).map((tone) => (
                <Button
                  key={tone}
                  variant="text"
                  onClick={() => toast(tone, t(`kit.alert.${tone}` as MessageKey))}
                >
                  {t("kit.toast")} · {t(`kit.tone.${tone}` as MessageKey)}
                </Button>
              ))}
            </div>
            <p className="hint">{t("kit.toastHint")}</p>
          </Section>
        </div>
      </div>
      {dialog && (
        <Dialog
          title={t("kit.dialogTitle")}
          onClose={() => setDialog(false)}
          footer={
            <div className="row-end">
              <Button variant="text" onClick={() => setDialog(false)}>
                {t("common.cancel")}
              </Button>
              <Button variant="primary" onClick={() => setDialog(false)}>
                {t("common.confirm")}
              </Button>
            </div>
          }
        >
          <p>{t("kit.dialogBody")}</p>
          <Field label={t("kit.fieldNormal")} />
        </Dialog>
      )}
    </AppShell>
  );
}
