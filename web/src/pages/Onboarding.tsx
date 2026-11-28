import { useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";

import { t } from "../i18n";
import { useSession } from "../session";
import { COUNTRIES, errorText } from "../shared";
import { NewRequirement } from "./Charity";
import { NewListing } from "./Dealer";

type Role = "dealer" | "charity";
type Step = "role" | "org" | "account" | "first" | "done";

// The steps a visitor sees counted; "role" is skipped when the landing page
// already chose it, so it isn't numbered.
const COUNTED: Step[] = ["org", "account", "first"];

function home(role: Role) {
  return role === "dealer" ? "/dealer" : "/charity";
}

/** Sign-up tailored to each side: who you are, your account, then your
 * first listing (dealer) or first need (charity) before the dashboard. */
export function OnboardingPage() {
  const { ready, me, canSignIn, signUp } = useSession();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const preset = params.get("role");
  const [role, setRole] = useState<Role | null>(preset === "dealer" || preset === "charity" ? preset : null);
  const [step, setStep] = useState<Step>(role ? "org" : "role");
  const [orgName, setOrgName] = useState("");
  const [country, setCountry] = useState<string>("DE");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!ready) return <p className="loading">{t("common.loading")}</p>;
  // Already signed in with a real account: nothing to onboard. (While our own
  // sign-up is in flight, `me` changes before the step does.)
  if (!busy && me && !me.anonymous && (step === "role" || step === "org" || step === "account")) {
    return <Navigate to="/" replace />;
  }

  function choose(r: Role) {
    setRole(r);
    setStep("org");
  }

  function submitOrg(e: FormEvent) {
    e.preventDefault();
    setStep("account");
  }

  async function submitAccount(e: FormEvent) {
    e.preventDefault();
    if (!role) return;
    setBusy(true);
    setError(null);
    try {
      await signUp(email.trim(), password, { role, orgName: orgName.trim(), countryCode: country });
      setStep("first");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const r = role ?? "charity";
  const index = COUNTED.indexOf(step);

  return (
    <div className="onboarding">
      <header className="landing-bar">
        <Link to="/" className="brand-name">
          {t("app.name")}
        </Link>
        {step !== "first" && step !== "done" && <Link to="/login">{t("onboarding.have_account")}</Link>}
      </header>

      <div className="panel onboarding-card">
        {index >= 0 && (
          <ol className="progress" aria-label={t("onboarding.progress", { n: index + 1, total: COUNTED.length })}>
            {COUNTED.map((s, i) => (
              <li key={s} className={i < index ? "done" : i === index ? "current" : ""}>
                {t(`onboarding.step.${s}`)}
              </li>
            ))}
          </ol>
        )}

        {step === "role" && (
          <div className="stack">
            <h1>{t("onboarding.role.title")}</h1>
            <div className="role-choice">
              {(["dealer", "charity"] as const).map((option) => (
                <button key={option} className="role-option" onClick={() => choose(option)}>
                  <strong>{t(`landing.${option}.title`)}</strong>
                  <span className="muted">{t(`onboarding.${option}.pitch`)}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {step === "org" && (
          <form className="stack" onSubmit={submitOrg}>
            <span className="eyebrow">{t(`landing.${r}.eyebrow`)}</span>
            <h1>{t(`onboarding.${r}.org_title`)}</h1>
            <p className="muted">{t(`onboarding.${r}.org_intro`)}</p>
            <label>
              <span>{t(`onboarding.${r}.org_name`)}</span>
              <input
                required
                minLength={2}
                maxLength={120}
                autoFocus
                value={orgName}
                placeholder={t(`onboarding.${r}.org_placeholder`)}
                onChange={(e) => setOrgName(e.target.value)}
              />
            </label>
            <label>
              <span>{t(`onboarding.${r}.country`)}</span>
              <select value={country} onChange={(e) => setCountry(e.target.value)}>
                {COUNTRIES.map((c) => (
                  <option key={c} value={c}>
                    {t(`country.${c}`)}
                  </option>
                ))}
              </select>
            </label>
            <div className="actions">
              {!preset && (
                <button type="button" className="link" onClick={() => setStep("role")}>
                  {t("onboarding.back")}
                </button>
              )}
              <button type="submit" className="primary" disabled={orgName.trim().length < 2}>
                {t("onboarding.continue")}
              </button>
            </div>
          </form>
        )}

        {step === "account" && (
          <form className="stack" onSubmit={submitAccount}>
            <h1>{t("onboarding.account.title")}</h1>
            <p className="muted">{t("onboarding.account.intro", { org: orgName.trim() })}</p>
            {canSignIn ? (
              <>
                <label>
                  <span>{t("session.email")}</span>
                  <input
                    type="email"
                    autoComplete="email"
                    required
                    autoFocus
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                  />
                </label>
                <label>
                  <span>{t("session.password")}</span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    required
                    minLength={8}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                  />
                  <span className="hint">{t("onboarding.account.password_hint")}</span>
                </label>
              </>
            ) : (
              <p className="err">{t("onboarding.signup_unavailable")}</p>
            )}
            {error && <p className="err">{error}</p>}
            <div className="actions">
              <button type="button" className="link" onClick={() => setStep("org")}>
                {t("onboarding.back")}
              </button>
              <button type="submit" className="primary" disabled={busy || !canSignIn}>
                {t("onboarding.account.create")}
              </button>
            </div>
          </form>
        )}

        {step === "first" && me && (
          <div className="stack">
            <h1>{t(`onboarding.${r}.first_title`)}</h1>
            <p className="muted">{t(`onboarding.${r}.first_intro`)}</p>
            {r === "dealer" ? (
              <NewListing me={me} onCreated={async () => setStep("done")} />
            ) : (
              <NewRequirement me={me} onCreated={async () => setStep("done")} />
            )}
            <div className="actions">
              <button className="link" onClick={() => navigate(home(r))}>
                {t("onboarding.skip")}
              </button>
            </div>
          </div>
        )}

        {step === "done" && (
          <div className="stack">
            <h1>{t("onboarding.done.title")}</h1>
            <p className="muted">{t(`onboarding.${r}.done_intro`)}</p>
            <ul className="ticks">
              <li>{t(`onboarding.${r}.next1`)}</li>
              <li>{t(`onboarding.${r}.next2`)}</li>
            </ul>
            <div className="actions">
              <button className="primary" onClick={() => navigate(home(r))}>
                {t(`onboarding.${r}.go`)}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
