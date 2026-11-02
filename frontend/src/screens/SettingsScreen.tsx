import { Link } from "react-router-dom";
import { AppShell } from "../components/Shell";
import { t, type MessageKey } from "../i18n";
import { can, isSupervisor, useSession } from "../session";

interface Entry {
  to: string;
  title: MessageKey;
  body: MessageKey;
  show: boolean;
}

/** صفحة الإعدادات (وثيقة التصميم 8 و11): مدخل واحد في القائمة لكل الإعدادات بحسب الصلاحية. */
export function SettingsScreen() {
  const { user } = useSession();
  const sup = isSupervisor(user);
  const entries: Entry[] = [
    {
      to: "/settings/preferences",
      title: "nav.preferences",
      body: "settings.body.preferences",
      show: true,
    },
    { to: "/settings/identity", title: "nav.identity", body: "settings.body.identity", show: sup },
    { to: "/staff", title: "nav.staff", body: "settings.body.staff", show: sup },
    { to: "/system", title: "nav.system", body: "settings.body.system", show: sup },
    {
      to: "/settings/sounds",
      title: "nav.sounds",
      body: "settings.body.sounds",
      show: can(user, "settings.identity"),
    },
    { to: "/alerts", title: "nav.alerts", body: "settings.body.alerts", show: true },
    {
      to: "/audit",
      title: "nav.audit",
      body: "settings.body.audit",
      show: can(user, "audit.view"),
    },
    { to: "/settings/license", title: "nav.license", body: "settings.body.license", show: sup },
    { to: "/settings/update", title: "nav.update", body: "settings.body.update", show: sup },
    {
      to: "/design/components",
      title: "nav.components",
      body: "settings.body.components",
      show: sup,
    },
  ];
  return (
    <AppShell title={t("nav.settings")}>
      <div className="settings-grid">
        {entries
          .filter((e) => e.show)
          .map((e) => (
            <Link key={e.to} to={e.to} className="card settings-card">
              <strong>{t(e.title)}</strong>
              <span className="hint">{t(e.body)}</span>
            </Link>
          ))}
      </div>
    </AppShell>
  );
}
