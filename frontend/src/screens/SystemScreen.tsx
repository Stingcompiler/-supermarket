import { useEffect, useState } from "react";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { Field, SelectField } from "../components/ui";
import { get, put } from "../http";
import { t } from "../i18n";
import { can, useSession } from "../session";
import { HealthScreen } from "./HealthScreen";

export function SystemScreen() {
  const { readOnly } = useSession();
  const [printers, setPrinters] = useState<{ id: string; name: string }[]>([]);
  const [printerId, setPrinterId] = useState("");
  const [paper, setPaper] = useState(80);
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => {
    get<{ printer_id: string; paper_mm: number; printers: { id: string; name: string }[] }>(
      "/api/settings/printer/",
    )
      .then((r) => {
        setPrinters(r.printers);
        setPrinterId(r.printer_id);
        setPaper(r.paper_mm);
      })
      .catch(() => undefined);
  }, []);
  return (
    <AppShell title={t("system.title")}>
      {!readOnly && (
        <section className="card">
          <h2 className="card-title">{t("system.printer")}</h2>
          <div className="row">
            <SelectField
              label={t("system.printer")}
              value={printerId}
              onChange={(e) => setPrinterId(e.target.value)}
            >
              <option value="">—</option>
              {printers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </SelectField>
            <SelectField
              label={t("system.paper")}
              value={paper}
              onChange={(e) => setPaper(Number(e.target.value))}
            >
              <option value={58}>{t("print.paper58")}</option>
              <option value={80}>{t("print.paper80")}</option>
            </SelectField>
            <Button
              variant="primary"
              onClick={async () => {
                await put("/api/settings/printer/", { printer_id: printerId, paper_mm: paper });
                setNote(t("system.saved"));
              }}
            >
              {t("system.savePrinter")}
            </Button>
          </div>
          {note && <p>{note}</p>}
        </section>
      )}
      <StorePolicy />
      <ScaleSettings />
      <HealthScreen />
    </AppShell>
  );
}

function ScaleSettings() {
  const { user, readOnly } = useSession();
  const [s, setS] = useState({ prefixes: "", plu_digits: 5, mode: "weight" });
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => {
    get<typeof s>("/api/settings/scale/")
      .then(setS)
      .catch(() => undefined);
  }, []);
  const edit = !readOnly && can(user, "catalog.manage");
  return (
    <section className="card">
      <h2 className="card-title">{t("scale.title")}</h2>
      <div className="row">
        <Field
          label={t("scale.prefixes")}
          className="ltr"
          value={s.prefixes}
          disabled={!edit}
          onChange={(e) => setS({ ...s, prefixes: e.target.value })}
        />
        <SelectField
          label={t("scale.digits")}
          value={s.plu_digits}
          disabled={!edit}
          onChange={(e) => setS({ ...s, plu_digits: Number(e.target.value) })}
        >
          {[4, 5, 6].map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </SelectField>
        <SelectField
          label={t("scale.mode")}
          value={s.mode}
          disabled={!edit}
          onChange={(e) => setS({ ...s, mode: e.target.value })}
        >
          <option value="weight">{t("scale.weight")}</option>
          <option value="price">{t("scale.price")}</option>
        </SelectField>
        {edit && (
          <Button
            onClick={async () => {
              try {
                setS(await put<typeof s>("/api/settings/scale/", s));
                setNote(t("system.saved"));
              } catch (err) {
                setNote(err instanceof Error ? err.message : String(err));
              }
            }}
          >
            {t("scale.save")}
          </Button>
        )}
      </div>
      {note && <p>{note}</p>}
    </section>
  );
}

function StorePolicy() {
  const { user, readOnly, refresh } = useSession();
  const [allow, setAllow] = useState<boolean | null>(null);
  useEffect(() => {
    get<{ allow_negative_stock: boolean }>("/api/settings/store/")
      .then((s) => setAllow(s.allow_negative_stock))
      .catch(() => setAllow(null));
  }, []);
  if (allow === null) return null;
  const edit = !readOnly && user?.role === "owner";
  return (
    <section className="card">
      <h2 className="card-title">{t("store.title")}</h2>
      <label className="check">
        <input
          type="checkbox"
          checked={allow}
          disabled={!edit}
          onChange={async (e) => {
            const r = await put<{ allow_negative_stock: boolean }>("/api/settings/store/", {
              allow_negative_stock: e.target.checked,
            });
            setAllow(r.allow_negative_stock);
            await refresh();
          }}
        />
        {t("store.allowNegative")}
      </label>
    </section>
  );
}
