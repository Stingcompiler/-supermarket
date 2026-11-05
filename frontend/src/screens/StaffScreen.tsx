import { useCallback, useEffect, useState } from "react";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { DataTable, Dialog, Field, InlineError, SelectField, StatusBadge } from "../components/ui";
import { dateTime } from "../format";
import { get, HttpError, patch, post, put } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, useSession } from "../session";
import type { User } from "../types";

interface Matrix {
  permissions: { code: string; name_ar: string; delegable: boolean }[];
  roles: {
    code: string;
    name_ar: string;
    grants: Record<string, boolean>;
    defaults: Record<string, boolean>;
  }[];
  user_overrides: {
    user_id: string;
    user: string;
    permission: string;
    granted: boolean;
    granted_by: string;
    at: string;
  }[];
}

const ROLES = ["manager", "cashier", "stock", "reports"] as const;

export function StaffScreen() {
  const { user } = useSession();
  const owner = can(user, "staff.manage");
  const [staff, setStaff] = useState<User[]>([]);
  const [matrix, setMatrix] = useState<Matrix | null>(null);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<User | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    get<User[]>("/api/staff/")
      .then(setStaff)
      .catch(() => setStaff([]));
    get<Matrix>("/api/permissions/")
      .then(setMatrix)
      .catch(() => setMatrix(null));
  }, []);
  useEffect(load, [load]);

  const setRole = async (role: string, permission: string, granted: boolean | null) => {
    setError(null);
    try {
      setMatrix(await put<Matrix>("/api/permissions/", { role, permission, granted }));
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  const toggleActive = async (u: User) => {
    try {
      await patch(`/api/staff/${u.id}/`, { is_active: !u.is_active });
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  return (
    <AppShell
      title={t("staff.title")}
      actions={
        owner ? <Button onClick={() => setAdding(true)}>{t("staff.add")}</Button> : undefined
      }
    >
      <InlineError message={error} />
      <section className="card">
        <DataTable
          empty="—"
          columns={[
            { key: "name", label: t("staff.name") },
            { key: "username", label: t("staff.username") },
            { key: "role", label: t("staff.role") },
            { key: "status", label: t("staff.status") },
            { key: "actions", label: "" },
          ]}
          rows={staff.map((u) => ({
            id: u.id,
            cells: {
              name: u.display_name,
              username: <span className="ltr">{u.username}</span>,
              role: u.role_label,
              status: (
                <StatusBadge tone={u.is_active ? "success" : "neutral"}>
                  {u.is_active ? t("staff.active") : t("staff.inactive")}
                </StatusBadge>
              ),
              actions:
                owner && u.role !== "owner" ? (
                  <span className="row">
                    <Button size="sm" onClick={() => setEditing(u)}>
                      {t("staff.reset")}
                    </Button>
                    <Button
                      size="sm"
                      variant={u.is_active ? "danger" : "secondary"}
                      onClick={() => toggleActive(u)}
                    >
                      {u.is_active ? t("staff.disable") : t("staff.enable")}
                    </Button>
                  </span>
                ) : null,
            },
          }))}
        />
      </section>
      {matrix && (
        <section className="card">
          <h2 className="card-title">{t("staff.matrix")}</h2>
          <p className="hint">{t("staff.matrixHint")}</p>
          <div className="table-wrap">
            <table className="table matrix">
              <thead>
                <tr>
                  <th />
                  {ROLES.map((r) => (
                    <th key={r}>{t(`role.${r}` as MessageKey)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {matrix.permissions.map((p) => (
                  <tr key={p.code}>
                    <td>
                      {p.name_ar}
                      {!p.delegable && (
                        <>
                          {" "}
                          <StatusBadge tone="neutral">{t("staff.notDelegable")}</StatusBadge>
                        </>
                      )}
                    </td>
                    {ROLES.map((r) => {
                      const role = matrix.roles.find((x) => x.code === r);
                      if (!role) return <td key={r} />;
                      const value = role.grants[p.code];
                      const changed = value !== role.defaults[p.code];
                      return (
                        <td key={r} data-align="end">
                          <label className="check">
                            <input
                              type="checkbox"
                              checked={value}
                              // غير القابلة للتفويض لا تُمنح لدور (الخادم يرفض 422)؛ سحبها ممكن
                              disabled={!owner || (!p.delegable && !value)}
                              aria-label={`${p.name_ar} — ${t(`role.${r}` as MessageKey)}`}
                              onChange={(e) => setRole(r, p.code, e.target.checked)}
                            />
                            {changed && owner && (
                              <Button
                                size="sm"
                                variant="text"
                                onClick={() => setRole(r, p.code, null)}
                              >
                                {t("staff.default")}
                              </Button>
                            )}
                          </label>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">{t("staff.delegations")}</h3>
          {!matrix.user_overrides.length && <p className="hint">{t("staff.noDelegations")}</p>}
          {matrix.user_overrides.map((o) => (
            <p key={`${o.user_id}-${o.permission}`}>
              <StatusBadge tone={o.granted ? "info" : "warning"}>
                {o.granted ? t("staff.granted") : t("staff.denied")}
              </StatusBadge>{" "}
              {o.user} — {matrix.permissions.find((p) => p.code === o.permission)?.name_ar} ·{" "}
              {t("staff.by")} {o.granted_by} · <span className="ltr">{dateTime(o.at)}</span>
            </p>
          ))}
        </section>
      )}
      {adding && (
        <StaffForm
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            load();
          }}
        />
      )}
      {editing && matrix && (
        <StaffEdit
          user={editing}
          matrix={matrix}
          onClose={() => setEditing(null)}
          onChanged={(m) => {
            if (m) setMatrix(m);
            load();
          }}
        />
      )}
    </AppShell>
  );
}

function StaffForm({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({
    display_name: "",
    username: "",
    role: "cashier",
    password: "",
    pin: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await post("/api/staff/", { ...f, pin: f.pin || undefined });
      onSaved();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={t("staff.add")}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" onClick={submit} disabled={busy}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="grid-2">
        <Field
          label={t("staff.name")}
          value={f.display_name}
          onChange={(e) => setF({ ...f, display_name: e.target.value })}
        />
        <Field
          label={t("staff.username")}
          className="ltr"
          value={f.username}
          onChange={(e) => setF({ ...f, username: e.target.value })}
        />
        <SelectField
          label={t("staff.role")}
          value={f.role}
          onChange={(e) => setF({ ...f, role: e.target.value })}
        >
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {t(`role.${r}` as MessageKey)}
            </option>
          ))}
        </SelectField>
        <Field
          label={t("staff.password")}
          type="password"
          value={f.password}
          onChange={(e) => setF({ ...f, password: e.target.value })}
        />
        <Field
          label={t("staff.pin")}
          type="password"
          inputMode="numeric"
          className="ltr"
          value={f.pin}
          onChange={(e) => setF({ ...f, pin: e.target.value })}
        />
      </div>
      <InlineError message={error} />
    </Dialog>
  );
}

function StaffEdit(props: {
  user: User;
  matrix: Matrix;
  onClose: () => void;
  onChanged: (m?: Matrix) => void;
}) {
  const { user, matrix } = props;
  const [pin, setPin] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const role = matrix.roles.find((r) => r.code === user.role);
  const overrides = matrix.user_overrides.filter((o) => o.user_id === user.id);

  const reset = async () => {
    setError(null);
    try {
      await patch(`/api/staff/${user.id}/`, {
        pin: pin || undefined,
        password: password || undefined,
      });
      setPin("");
      setPassword("");
      props.onChanged();
      props.onClose();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };
  const override = async (permission: string, granted: boolean | null) => {
    setError(null);
    try {
      props.onChanged(
        await put<Matrix>("/api/permissions/", { user_id: user.id, permission, granted }),
      );
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };
  return (
    <Dialog title={`${user.display_name} — ${user.role_label}`} onClose={props.onClose} wide>
      <div className="grid-2">
        <Field
          label={t("staff.newPin")}
          type="password"
          inputMode="numeric"
          className="ltr"
          value={pin}
          onChange={(e) => setPin(e.target.value)}
        />
        <Field
          label={t("staff.newPassword")}
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </div>
      <div className="row-end">
        <Button variant="primary" onClick={reset} disabled={!pin && !password}>
          {t("staff.reset")}
        </Button>
      </div>
      <h3 className="sub-title">{t("staff.perUser")}</h3>
      <div className="perm-list">
        {matrix.permissions.map((p) => {
          const o = overrides.find((x) => x.permission === p.code);
          const fromRole = role?.grants[p.code] ?? false;
          const effective = o ? o.granted : fromRole;
          return (
            <div key={p.code} className="perm-row">
              <span>{p.name_ar}</span>
              <StatusBadge tone={effective ? "success" : "neutral"}>
                {o ? (o.granted ? t("staff.granted") : t("staff.denied")) : t("staff.fromRole")}
              </StatusBadge>
              <span className="row">
                {!effective && p.delegable && (
                  <Button size="sm" onClick={() => override(p.code, true)}>
                    {t("staff.delegate")}
                  </Button>
                )}
                {effective && (
                  <Button size="sm" variant="danger" onClick={() => override(p.code, false)}>
                    {t("staff.revoke")}
                  </Button>
                )}
                {o && (
                  <Button size="sm" variant="text" onClick={() => override(p.code, null)}>
                    {t("staff.resetToRole")}
                  </Button>
                )}
              </span>
            </div>
          );
        })}
      </div>
      <InlineError message={error} />
    </Dialog>
  );
}
