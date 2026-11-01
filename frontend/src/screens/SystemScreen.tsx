import { useEffect, useState } from "react";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { SelectField } from "../components/ui";
import { get, put } from "../http";
import { t } from "../i18n";
import { useSession } from "../session";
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
      <HealthScreen />
    </AppShell>
  );
}
