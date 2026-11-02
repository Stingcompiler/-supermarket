import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../components/Button";
import { Field, InlineError, PosterBackground } from "../components/ui";
import { dateTime } from "../format";
import { get, HttpError, post } from "../http";
import { t } from "../i18n";
import { usePublicIdentity } from "../identity";
import { useSession } from "../session";
import type { User } from "../types";

interface LoginUser {
  username: string;
  display_name: string;
  role: string;
  role_label: string;
  uses_password: boolean;
}

export function LoginForm(props: { onDone: (u: User) => void; lockedBy?: string }) {
  const [users, setUsers] = useState<LoginUser[]>([]);
  const [selected, setSelected] = useState<LoginUser | null>(null);
  const [secret, setSecret] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    get<LoginUser[]>("/api/auth/users/")
      .then(setUsers)
      .catch(() => setUsers([]));
  }, []);

  const submit = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      const body = selected.uses_password
        ? { username: selected.username, password: secret }
        : { username: selected.username, pin: secret };
      const r = await post<{ user: User }>("/api/auth/login/", body);
      setSecret("");
      props.onDone(r.user);
    } catch (err) {
      if (err instanceof HttpError) {
        const b = err.body;
        let msg = err.message;
        if (typeof b.locked_until === "string")
          msg = `${t("login.locked")} ${dateTime(b.locked_until)}`;
        else if (typeof b.remaining_attempts === "number")
          msg = `${err.message} — ${t("login.attemptsLeft")} ${b.remaining_attempts}`;
        setError(msg);
      } else setError(String(err));
      setSecret("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <div className="field">
        <span className="field-label">{t("login.chooseUser")}</span>
        <div className="user-pills">
          {users.map((u) => (
            <button
              key={u.username}
              type="button"
              className="pill pill-dark"
              data-active={selected?.username === u.username ? "true" : undefined}
              onClick={() => {
                setSelected(u);
                setSecret("");
                setError(null);
              }}
            >
              {u.display_name} <small>{u.role_label}</small>
            </button>
          ))}
        </div>
      </div>
      {selected && (
        <Field
          key={selected.username}
          label={selected.uses_password ? t("login.password") : t("login.pin")}
          type="password"
          inputMode={selected.uses_password ? undefined : "numeric"}
          autoFocus
          autoComplete="off"
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
          className="ltr"
        />
      )}
      <InlineError message={error} />
      <Button variant="primary" size="lg" type="submit" disabled={!selected || !secret || busy}>
        {t("login.submit")}
      </Button>
    </form>
  );
}

export function LoginScreen() {
  const navigate = useNavigate();
  const { setUser, status } = useSession();
  const identity = usePublicIdentity();
  return (
    <PosterBackground>
      <div className="login-layout">
        <div className="login-hero">
          {identity?.logo_url && <img className="login-logo" src={identity.logo_url} alt="" />}
          <p className="poster-kicker">{status?.store_name}</p>
          <h1 className="poster-title">{t("login.greeting")}</h1>
          <p className="poster-sub">{identity?.welcome_text || t("login.subtitle")}</p>
        </div>
        <div className="glass-card login-card">
          <h2>{t("login.title")}</h2>
          <LoginForm
            onDone={(u) => {
              setUser(u);
              navigate(u.role === "cashier" ? "/pos" : "/dashboard");
            }}
          />
        </div>
      </div>
    </PosterBackground>
  );
}
