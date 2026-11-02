import { useEffect, useState } from "react";
import { Button } from "../components/Button";
import { ImageCropper } from "../components/ImageCropper";
import { AppShell } from "../components/Shell";
import { Field, FilterPills, InlineError } from "../components/ui";
import { del, get, HttpError, post, put } from "../http";
import { t } from "../i18n";
import { IdentityCard, type Identity } from "../identity";
import { can, useSession } from "../session";

const MAX_SOURCE = 15 * 1024 * 1024;

/** تخصيص هوية المتجر بمعاينة حية (وثيقة التصميم 11). التوقيع خارج مساحة التخصيص. */
export function IdentityScreen() {
  const { user, readOnly, refresh } = useSession();
  const editable = !readOnly && can(user, "settings.identity");
  const [saved, setSaved] = useState<Identity | null>(null);
  const [draft, setDraft] = useState<Identity | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  // الصورة تُقص في المتصفح قبل الرفع (الشعار مربع، الخلفية 3:1)، فالأصل قد يكون أكبر من حد الخادم
  const [cropping, setCropping] = useState<{ kind: "logo" | "image"; file: File } | null>(null);

  useEffect(() => {
    get<Identity>("/api/settings/identity/")
      .then((d) => {
        setSaved(d);
        setDraft(d);
      })
      .catch(() => undefined);
  }, []);

  if (!draft || !saved)
    return (
      <AppShell title={t("identity.title")}>
        <p>{t("common.loading")}</p>
      </AppShell>
    );

  const set = (patchValue: Partial<Identity>) => setDraft({ ...draft, ...patchValue });

  const save = async () => {
    setError(null);
    setNote(null);
    try {
      const d = await put<Identity>("/api/settings/identity/", {
        name: draft.name,
        name_latin: draft.name_latin,
        phone: draft.phone,
        address: draft.address,
        welcome_text: draft.welcome_text,
        identity_color: draft.identity_color ?? "",
        identity_overlay: draft.identity_overlay ?? 40,
        language: draft.language,
        receipt_language: draft.receipt_language,
      });
      setSaved(d);
      setDraft(d);
      setNote(t("identity.saved"));
      await refresh();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  const upload = (kind: "logo" | "image", file: File | undefined) => {
    setError(null);
    if (!file) return;
    if (file.size > MAX_SOURCE) return setError(t("identity.sourceTooBig"));
    setCropping({ kind, file });
  };

  const sendCropped = async (kind: "logo" | "image", base64: string) => {
    setCropping(null);
    try {
      const d = await post<Identity>(`/api/identity/${kind}/`, { data_base64: base64 });
      setSaved(d);
      setDraft({ ...draft, logo_url: d.logo_url, image_url: d.image_url });
      setVersion((v) => v + 1);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  const remove = async (kind: "logo" | "image") => {
    try {
      const d = await del<Identity>(`/api/identity/${kind}/`);
      setDraft({ ...draft, logo_url: d.logo_url, image_url: d.image_url });
      setVersion((v) => v + 1);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  return (
    <AppShell title={t("identity.title")}>
      <div className="split">
        <section className="card split-main stack">
          <div className="grid-4">
            <Field
              label={t("identity.name")}
              disabled={!editable}
              value={draft.name}
              onChange={(e) => set({ name: e.target.value })}
            />
            <Field
              label={t("identity.nameLatin")}
              className="ltr"
              disabled={!editable}
              value={draft.name_latin ?? ""}
              onChange={(e) => set({ name_latin: e.target.value })}
            />
            <Field
              label={t("identity.phone")}
              className="ltr"
              disabled={!editable}
              value={draft.phone ?? ""}
              onChange={(e) => set({ phone: e.target.value })}
            />
            <Field
              label={t("identity.address")}
              disabled={!editable}
              value={draft.address ?? ""}
              onChange={(e) => set({ address: e.target.value })}
            />
          </div>
          <Field
            label={t("identity.welcome")}
            disabled={!editable}
            value={draft.welcome_text ?? ""}
            onChange={(e) => set({ welcome_text: e.target.value })}
          />
          <div className="row">
            <label className="field-label" htmlFor="identity-color">
              {t("identity.color")}
            </label>
            <input
              id="identity-color"
              type="color"
              disabled={!editable}
              value={draft.identity_color || "#1e293b"}
              onChange={(e) => set({ identity_color: e.target.value })}
            />
            {editable && draft.identity_color && (
              <Button size="sm" variant="text" onClick={() => set({ identity_color: "" })}>
                {t("identity.noColor")}
              </Button>
            )}
          </div>
          <label className="field-label" htmlFor="identity-overlay">
            {t("identity.overlay")} <span className="ltr">{draft.identity_overlay ?? 40}%</span>
          </label>
          <input
            id="identity-overlay"
            type="range"
            min={0}
            max={80}
            step={5}
            disabled={!editable}
            value={draft.identity_overlay ?? 40}
            onChange={(e) => set({ identity_overlay: Number(e.target.value) })}
          />
          {(["logo", "image"] as const).map((kind) => (
            <div key={kind} className="row">
              <span className="field-label">
                {kind === "logo" ? t("identity.logo") : t("identity.image")}
              </span>
              {editable && (
                <input
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  aria-label={kind === "logo" ? t("identity.logo") : t("identity.image")}
                  onChange={(e) => upload(kind, e.target.files?.[0])}
                />
              )}
              {editable && (kind === "logo" ? draft.logo_url : draft.image_url) && (
                <Button size="sm" variant="text" onClick={() => remove(kind)}>
                  {t("identity.remove")}
                </Button>
              )}
            </div>
          ))}
          <h2 className="card-title">{t("identity.languages")}</h2>
          <span className="field-label">{t("identity.storeLanguage")}</span>
          <FilterPills
            value={draft.language === "en" ? "en" : "ar"}
            onChange={(v) => editable && set({ language: v })}
            options={[
              { value: "ar", label: "العربية" },
              { value: "en", label: "English" },
            ]}
          />
          <span className="field-label">{t("identity.receiptLanguage")}</span>
          <FilterPills
            value={draft.receipt_language === "en" ? "en" : "ar"}
            onChange={(v) => editable && set({ receipt_language: v })}
            options={[
              { value: "ar", label: "العربية" },
              { value: "en", label: "English" },
            ]}
          />
          <InlineError message={error} />
          {note && <p role="status">{note}</p>}
          {editable && (
            <div className="row-end">
              <Button variant="primary" onClick={save}>
                {t("common.save")}
              </Button>
            </div>
          )}
        </section>
        <aside className="split-side stack">
          <h2 className="card-title">{t("identity.preview")}</h2>
          <IdentityCard identity={draft} version={version} />
          <p className="hint">{t("identity.signatureNote")}</p>
        </aside>
      </div>
      {cropping && (
        <ImageCropper
          file={cropping.file}
          aspect={cropping.kind === "logo" ? 1 : 3}
          outWidth={cropping.kind === "logo" ? 256 : 1200}
          mime={cropping.kind === "logo" ? "image/png" : "image/jpeg"}
          title={cropping.kind === "logo" ? t("identity.logo") : t("identity.image")}
          onCancel={() => setCropping(null)}
          onDone={(b64) => void sendCropped(cropping.kind, b64)}
        />
      )}
    </AppShell>
  );
}
