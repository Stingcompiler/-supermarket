import { useState } from "react";
import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { DataTable, InlineError, StatusBadge } from "../components/ui";
import { get, HttpError, newKey, post } from "../http";
import { t } from "../i18n";

interface PreviewRow {
  line: number;
  status: "valid" | "error" | "duplicate";
  errors: string[];
  data: Record<string, string>;
}

interface Preview {
  rows: PreviewRow[];
  general: string[];
  counts: { valid: number; error: number; duplicate: number };
}

export function ImportScreen() {
  const [csv, setCsv] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [result, setResult] = useState<{ created: string[]; skipped_lines: number[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [importId, setImportId] = useState(newKey);

  const readFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = () => {
      setCsv(String(reader.result ?? ""));
      setPreview(null);
      setResult(null);
    };
    reader.readAsText(file, "utf-8");
  };

  const doPreview = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setPreview(await post<Preview>("/api/import/products/preview/", { csv }));
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const doCommit = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(
        await post<{ created: string[]; skipped_lines: number[] }>(
          "/api/import/products/commit/",
          { csv, import_id: importId },
          undefined,
          120000,
        ),
      );
      setPreview(null);
      setImportId(newKey());
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const tone = (s: PreviewRow["status"]) =>
    s === "valid" ? "success" : s === "error" ? "danger" : "warning";

  return (
    <AppShell title={t("import.title")}>
      <section className="card stack">
        <p className="hint">{t("import.hint")}</p>
        <div className="row">
          <label className="field">
            <span className="field-label">{t("import.file")}</span>
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => e.target.files?.[0] && readFile(e.target.files[0])}
            />
          </label>
          <Button
            variant="text"
            onClick={async () =>
              setCsv((await get<{ csv: string }>("/api/import/products/template/")).csv)
            }
          >
            {t("import.template")}
          </Button>
        </div>
        <textarea
          className="csv-input ltr"
          aria-label={t("import.paste")}
          placeholder={t("import.paste")}
          value={csv}
          onChange={(e) => {
            setCsv(e.target.value);
            setPreview(null);
          }}
        />
        <InlineError message={error} />
        <div className="row-end">
          <Button onClick={doPreview} disabled={busy || !csv.trim()}>
            {t("import.preview")}
          </Button>
          {preview && preview.counts.valid > 0 && (
            <Button variant="primary" onClick={doCommit} disabled={busy}>
              {t("import.commit")} (<span className="ltr">{preview.counts.valid}</span>)
            </Button>
          )}
        </div>
      </section>
      {result && (
        <Alert tone="success" title={t("import.done")}>
          <p>
            {t("import.created")}: <span className="ltr">{result.created.length}</span> ·{" "}
            {t("import.skipped")}:{" "}
            <span className="ltr">{result.skipped_lines.join(", ") || "—"}</span>
          </p>
        </Alert>
      )}
      {preview && (
        <section className="card stack">
          {preview.general.map((g) => (
            <Alert key={g} tone="warning" title={g} />
          ))}
          <p>
            <StatusBadge tone="success">
              {t("import.valid")} <span className="ltr">{preview.counts.valid}</span>
            </StatusBadge>{" "}
            <StatusBadge tone="danger">
              {t("import.error")} <span className="ltr">{preview.counts.error}</span>
            </StatusBadge>{" "}
            <StatusBadge tone="warning">
              {t("import.duplicate")} <span className="ltr">{preview.counts.duplicate}</span>
            </StatusBadge>
          </p>
          <DataTable
            empty={t("import.nothing")}
            columns={[
              { key: "line", label: t("import.line") },
              { key: "status", label: t("cust.status") },
              { key: "sku", label: t("product.sku") },
              { key: "name", label: t("product.name") },
              { key: "price", label: t("product.price"), align: "end" },
              { key: "errors", label: t("import.problems") },
            ]}
            rows={preview.rows.map((r) => ({
              id: String(r.line),
              tone: r.status === "error" ? "danger" : undefined,
              cells: {
                line: <span className="ltr">{r.line}</span>,
                status: <StatusBadge tone={tone(r.status)}>{t(`import.${r.status}`)}</StatusBadge>,
                sku: <span className="ltr">{r.data.sku}</span>,
                name: r.data.name_ar,
                price: <span className="ltr">{r.data.sale_price}</span>,
                errors: r.errors.join(" · "),
              },
            }))}
          />
        </section>
      )}
    </AppShell>
  );
}
