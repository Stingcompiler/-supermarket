import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { useAlerts } from "../alerts";
import { dateTime } from "../format";
import { get, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, isSupervisor, useSession } from "../session";
import { Button } from "./Button";
import { Footer } from "./Footer";

interface NavItem {
  to: string;
  label: MessageKey;
  badge?: number;
  show?: boolean;
}

/** شريط دائم للتنبيهات المانعة (امتلاء القرص…) حتى يزول السبب. */
export function BlockingBanner() {
  const { blocking } = useAlerts();
  if (!blocking.length) return null;
  return (
    <div className="blocking-banner" role="alert">
      <strong>{t("alerts.level.blocking")}</strong>
      {blocking.map((b) => (
        <span key={b.id}>{b.rule_name}</span>
      ))}
      <Link to="/alerts">{t("alerts.open")}</Link>
    </div>
  );
}

export function ReaderBanner() {
  const { status, refresh, setUser } = useSession();
  const navigate = useNavigate();
  if (status?.mode !== "reader" || !status.reader) return null;
  const exit = async () => {
    await post("/api/reader/exit/");
    setUser(null);
    await refresh();
    navigate("/");
  };
  return (
    <div className="reader-banner" role="status">
      <strong>{t("reader.banner")}</strong>
      <span>·</span>
      <span>{status.reader.store_name}</span>
      <span>·</span>
      <span>
        {t("reader.asOf")} <span className="ltr">{dateTime(status.reader.data_as_of)}</span>
      </span>
      <Button variant="text" size="sm" onClick={exit}>
        {t("reader.exit")}
      </Button>
    </div>
  );
}

export function AppShell({
  title,
  children,
  actions,
}: {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
}) {
  const { user, status, readOnly, logout } = useSession();
  const navigate = useNavigate();
  const [overdue, setOverdue] = useState(0);
  const [lastBackup, setLastBackup] = useState<string | null>(null);
  const alerts = useAlerts();

  useEffect(() => {
    get<{ overdue: { customers: number }; last_backup: { at: string } | null }>("/api/dashboard/")
      .then((d) => {
        setOverdue(d.overdue.customers);
        setLastBackup(d.last_backup?.at ?? null);
      })
      .catch(() => undefined);
  }, []);

  const sections: { label: MessageKey; items: NavItem[] }[] = [
    {
      label: "nav.section.main",
      items: [
        { to: "/dashboard", label: "nav.dashboard" },
        {
          to: "/pos",
          label: "nav.pos",
          show: !readOnly && user?.role !== "reports" && user?.role !== "stock",
        },
      ],
    },
    {
      label: "nav.section.sales",
      items: [
        { to: "/customers", label: "nav.customers", badge: overdue },
        { to: "/reports", label: "nav.reports" },
      ],
    },
    {
      label: "nav.section.stock",
      items: [
        { to: "/products", label: "nav.products" },
        { to: "/purchases", label: "nav.purchases", show: can(user, "purchase.manage") },
        { to: "/inventory", label: "nav.inventory", show: can(user, "inventory.count") },
        { to: "/reprice", label: "nav.reprice", show: !readOnly && can(user, "catalog.reprice") },
      ],
    },
    {
      label: "nav.section.admin",
      items: [
        { to: "/shift", label: "nav.shift" },
        { to: "/alerts", label: "nav.alerts", badge: alerts.unread },
        { to: "/backup", label: "nav.backup" },
        { to: "/staff", label: "nav.staff", show: isSupervisor(user) },
        { to: "/audit", label: "nav.audit", show: can(user, "audit.view") },
        { to: "/system", label: "nav.system", show: isSupervisor(user) },
        { to: "/settings/sounds", label: "nav.sounds", show: can(user, "settings.identity") },
        { to: "/settings/identity", label: "nav.identity", show: isSupervisor(user) },
        { to: "/settings/license", label: "nav.license", show: isSupervisor(user) },
        { to: "/settings/update", label: "nav.update", show: isSupervisor(user) },
        { to: "/settings/preferences", label: "nav.preferences" },
        { to: "/design/components", label: "nav.components", show: isSupervisor(user) },
      ],
    },
  ];

  return (
    <div className="shell">
      <ReaderBanner />
      <BlockingBanner />
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">ر</span>
          <span className="brand-text">
            <strong>{t("app.shortName")}</strong>
            <small>{status?.store_name}</small>
          </span>
        </div>
        <h1 className="topbar-title">{title}</h1>
        <div className="topbar-actions">
          {actions}
          <Button
            variant="text"
            aria-label={`${t("nav.alerts")} ${alerts.unread}`}
            onClick={() => navigate("/alerts")}
          >
            {t("nav.alerts")}
            {alerts.unread > 0 && <span className="sidebar-badge ltr">{alerts.unread}</span>}
          </Button>
          {!readOnly && user?.role !== "reports" && user?.role !== "stock" && (
            <Button variant="primary" onClick={() => navigate("/pos")}>
              {t("nav.pos")}
            </Button>
          )}
          <div className="user-chip">
            <span className="avatar">{user?.display_name.slice(0, 1)}</span>
            <span>
              <strong>{user?.display_name}</strong>
              <small>{user?.role_label}</small>
            </span>
          </div>
          <Button
            variant="text"
            onClick={async () => {
              await logout();
              navigate("/login");
            }}
          >
            {t("nav.logout")}
          </Button>
        </div>
      </header>
      <div className="shell-body">
        <nav className="sidebar" aria-label={t("app.title")}>
          {sections.map((s) => (
            <div key={s.label} className="sidebar-section">
              <div className="sidebar-section-title">{t(s.label)}</div>
              {s.items
                .filter((i) => i.show !== false)
                .map((i) => (
                  <NavLink key={i.to} to={i.to} className="sidebar-item">
                    <span>{t(i.label)}</span>
                    {!!i.badge && <span className="sidebar-badge ltr">{i.badge}</span>}
                  </NavLink>
                ))}
            </div>
          ))}
          <div className="sidebar-backup">
            <div className="sidebar-section-title">{t("nav.lastBackup")}</div>
            <div className="ltr">{lastBackup ? dateTime(lastBackup) : t("nav.noBackup")}</div>
            <NavLink to="/backup">{t("nav.backup")}</NavLink>
          </div>
        </nav>
        <main className="content">{children}</main>
      </div>
      <Footer showStatus />
    </div>
  );
}
