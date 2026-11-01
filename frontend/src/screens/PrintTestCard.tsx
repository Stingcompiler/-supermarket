import { useEffect, useState } from "react";
import { api, ApiError, type Printer } from "../api";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { Card } from "../components/Card";
import { t } from "../i18n";

type Outcome =
  | { kind: "ok"; detail: string }
  | { kind: "failed"; detail: string }
  | { kind: "unknown"; detail: string };

export function PrintTestCard() {
  const [printers, setPrinters] = useState<Printer[] | null>(null);
  const [printerId, setPrinterId] = useState("");
  const [paper, setPaper] = useState<58 | 80>(80);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  useEffect(() => {
    api
      .printers()
      .then((list) => {
        setPrinters(list);
        if (list.length) setPrinterId(list[0].id);
      })
      .catch(() => setPrinters([]));
  }, []);

  const send = async () => {
    setBusy(true);
    setOutcome(null);
    try {
      const res = await api.printTest(printerId, paper);
      setOutcome(
        res.ok ? { kind: "ok", detail: res.detail } : { kind: "failed", detail: res.detail },
      );
    } catch (err) {
      const e = err instanceof ApiError ? err : new ApiError(String(err), null);
      // بلا رد من الخادم لا نعرف النتيجة؛ لا نعلن نجاحاً ولا فشلاً مؤكداً.
      setOutcome(
        e.status === null
          ? { kind: "unknown", detail: e.message }
          : { kind: "failed", detail: e.message },
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title={t("print.title")}>
      {printers !== null && printers.length === 0 ? (
        <p>{t("print.noPrinters")}</p>
      ) : (
        <div className="row">
          <div className="field">
            <label htmlFor="printer">{t("print.printer")}</label>
            <select id="printer" value={printerId} onChange={(e) => setPrinterId(e.target.value)}>
              {(printers ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="paper">{t("print.paper")}</label>
            <select
              id="paper"
              value={paper}
              onChange={(e) => setPaper(Number(e.target.value) === 58 ? 58 : 80)}
            >
              <option value={58}>{t("print.paper58")}</option>
              <option value={80}>{t("print.paper80")}</option>
            </select>
          </div>
          <Button variant="primary" onClick={send} disabled={busy || !printerId}>
            {busy ? t("print.sending") : t("print.send")}
          </Button>
        </div>
      )}
      {outcome?.kind === "ok" && <Alert tone="success" title={t("print.ok")} />}
      {outcome?.kind === "failed" && (
        <Alert tone="danger" title={t("print.failed")}>
          <p>{outcome.detail}</p>
        </Alert>
      )}
      {outcome?.kind === "unknown" && (
        <Alert tone="warning" title={t("print.unknown")}>
          <p className="ltr">{outcome.detail}</p>
        </Alert>
      )}
    </Card>
  );
}
