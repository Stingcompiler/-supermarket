import { useNavigate } from "react-router-dom";
import { PosterBackground } from "../components/ui";
import { t } from "../i18n";

export function StartScreen() {
  const navigate = useNavigate();
  const options = [
    { to: "/setup", title: t("start.setup"), hint: t("start.setupHint"), primary: true },
    { to: "/reader/open", title: t("start.reader"), hint: t("start.readerHint") },
    { to: "/restore", title: t("start.restore"), hint: t("start.restoreHint"), danger: true },
  ];
  return (
    <PosterBackground>
      <h1 className="poster-title">{t("start.title")}</h1>
      <p className="poster-sub">{t("start.body")}</p>
      <div className="mode-grid">
        {options.map((o) => (
          <button
            key={o.to}
            type="button"
            className="glass-card mode-card"
            data-primary={o.primary ? "true" : undefined}
            data-danger={o.danger ? "true" : undefined}
            onClick={() => navigate(o.to)}
          >
            <strong>{o.title}</strong>
            <span>{o.hint}</span>
          </button>
        ))}
      </div>
    </PosterBackground>
  );
}
