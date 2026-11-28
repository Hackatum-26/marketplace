import { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router";

import { t } from "../i18n";
import { useSession } from "../session";
import { errorText } from "../shared";

const SIDES = [
  { role: "dealer", points: ["landing.dealer.p1", "landing.dealer.p2", "landing.dealer.p3"] },
  { role: "charity", points: ["landing.charity.p1", "landing.charity.p2", "landing.charity.p3"] },
] as const;

const STEPS = ["landing.step1", "landing.step2", "landing.step3"];

/** Public front page. Signed-in visitors go straight to their own page. */
export function LandingPage() {
  const { ready, me, continueAsDemo } = useSession();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!ready) return <p className="loading">{t("common.loading")}</p>;
  if (me) return <Navigate to={me.role === "dealer" ? "/dealer" : "/charity"} replace />;

  async function demo() {
    setBusy(true);
    setError(null);
    try {
      await continueAsDemo();
      navigate("/charity");
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <div className="landing">
      <header className="landing-bar">
        <span className="brand-name">{t("app.name")}</span>
        <Link to="/login">{t("session.sign_in")}</Link>
      </header>

      <section className="hero">
        <h1>{t("landing.title")}</h1>
        <p className="hero-lede">{t("landing.lede")}</p>
      </section>

      <section className="sides" aria-label={t("landing.choose")}>
        {SIDES.map((side) => (
          <article key={side.role} className={`panel side side-${side.role}`}>
            <span className="eyebrow">{t(`landing.${side.role}.eyebrow`)}</span>
            <h2>{t(`landing.${side.role}.title`)}</h2>
            <ul className="ticks">
              {side.points.map((p) => (
                <li key={p}>{t(p)}</li>
              ))}
            </ul>
            <Link className="button primary" to={`/start?role=${side.role}`}>
              {t(`landing.${side.role}.cta`)}
            </Link>
          </article>
        ))}
      </section>

      <section className="how">
        <h2>{t("landing.how")}</h2>
        <ol className="how-steps">
          {STEPS.map((key, i) => (
            <li key={key}>
              <span className="how-n">{i + 1}</span>
              <span>{t(key)}</span>
            </li>
          ))}
        </ol>
      </section>

      <footer className="landing-foot">
        <span className="muted">{t("landing.demo_prompt")}</span>
        <button className="secondary" disabled={busy} onClick={() => void demo()}>
          {t("session.continue_demo")}
        </button>
        {error && <p className="err">{error}</p>}
      </footer>
    </div>
  );
}
