/** قائمة الجرس المنسدلة (وثيقة التصميم 9، الصف 12): آخر التنبيهات النشطة بدرجاتها، و«عرض الكل». */
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAlerts, type AlertItem } from "../alerts";
import { describe, LEVEL_TONE, linkFor } from "../alertText";
import { get, post } from "../http";
import { t, type MessageKey } from "../i18n";
import { useSession } from "../session";
import { Button } from "./Button";
import { StatusBadge } from "./ui";

const LIMIT = 6;

export function AlertsMenu() {
  const { unread, refresh } = useAlerts();
  const { readOnly } = useSession();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AlertItem[] | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  const load = useCallback(() => {
    get<{ items: AlertItem[] }>("/api/alerts/?status=active")
      .then((r) => setItems(r.items))
      .catch(() => setItems([]));
  }, []);

  const toggle = () => {
    if (!open) load();
    setOpen(!open);
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        button.current?.focus();
      }
    };
    const onClick = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  const go = (to: string) => {
    setOpen(false);
    navigate(to);
  };

  return (
    <div className="alerts-menu" ref={root}>
      <button
        ref={button}
        type="button"
        className="btn"
        data-variant="text"
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={`${t("nav.alerts")} ${unread}`}
        onClick={toggle}
      >
        {t("nav.alerts")}
        {unread > 0 && <span className="sidebar-badge ltr">{unread}</span>}
      </button>
      {open && (
        <div className="alerts-pop" role="dialog" aria-label={t("nav.alerts")}>
          {items === null ? (
            <p className="hint">{t("common.loading")}</p>
          ) : items.length === 0 ? (
            <p className="hint">{t("alerts.empty")}</p>
          ) : (
            <ul className="alerts-pop-list">
              {items.slice(0, LIMIT).map((a) => {
                const to = linkFor(a);
                return (
                  <li key={a.id} data-read={a.read ? "true" : undefined}>
                    <button type="button" onClick={() => go(to ?? "/alerts")}>
                      <StatusBadge tone={LEVEL_TONE[a.level]}>
                        {t(`alerts.level.${a.level}` as MessageKey)}
                      </StatusBadge>
                      <strong>{a.rule_name}</strong>
                      {a.title && a.title !== a.rule_name && <span> — {a.title}</span>}
                      <span className="hint alerts-pop-detail">{describe(a)}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          <div className="row alerts-pop-foot">
            <Button size="sm" variant="text" onClick={() => go("/alerts")}>
              {t("alerts.viewAll")}
              {items && items.length > LIMIT ? ` (${items.length})` : ""}
            </Button>
            {!readOnly && items && items.length > 0 && (
              <Button
                size="sm"
                variant="text"
                onClick={async () => {
                  await post("/api/alerts/read-all/");
                  await refresh();
                  load();
                }}
              >
                {t("alerts.readAll")}
              </Button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
