import { useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";

import { t } from "../i18n";
import { useSession } from "../session";

export function LoginPage() {
  const { ready, me, canSignIn, signIn, continueAsDemo } = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const destination = location.state?.from === "/site" ? "/site" : "/";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!ready) return <p className="loading">{t("common.loading")}</p>;
  if (me) return <Navigate to={destination} replace />;

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      navigate(destination, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void run(() => signIn(email.trim(), password));
  }

  return (
    <div className="login">
      <div className="panel login-card">
        <h1>{t("app.name")}</h1>
        <p className="muted">{t("app.tagline")}</p>

        {canSignIn ? (
          <form onSubmit={onSubmit} className="stack">
            <label>
              <span>{t("session.email")}</span>
              <input
                type="email"
                autoComplete="username"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <label>
              <span>{t("session.password")}</span>
              <input
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            <button type="submit" className="primary" disabled={busy}>
              {t("session.sign_in")}
            </button>
          </form>
        ) : (
          <p className="muted">{t("session.sign_in_unavailable")}</p>
        )}

        {error && <p className="err">{error}</p>}

        <div className="divider">{t("common.or")}</div>
        <button className="secondary" disabled={busy} onClick={() => void run(continueAsDemo)}>
          {t("session.continue_demo")}
        </button>
        <p className="hint">{t("session.demo_hint")}</p>
        <p className="hint">
          {t("onboarding.new_here")} <Link to="/start">{t("onboarding.create_account")}</Link>
        </p>
      </div>
    </div>
  );
}
