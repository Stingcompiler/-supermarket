import { t } from "../i18n";

/** التوقيع ثابت خارج كل تخصيص؛ لا خاصية لإخفائه. */
export function Footer() {
  return (
    <footer className="app-footer" data-testid="signature">
      <span>{t("app.signature")}</span>
    </footer>
  );
}
