import { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router";

import { t } from "../i18n";
import { useSession } from "../session";
import { errorText } from "../shared";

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

      <main className="exchange-cover">
        <section className="hero">
          <h1>{t("landing.title")}</h1>
          <p className="hero-lede">{t("landing.lede")}</p>
          <div className="entry-actions">
            <Link className="button primary" to="/start?role=charity">{t("landing.charity.cta")}</Link>
            <Link to="/start?role=dealer">{t("landing.dealer.cta")}</Link>
          </div>
        </section>

        <figure className="material-plate">
          <img src="/clay-bricks.jpg" alt={t("landing.brick_photo")} width="960" height="720" />
          <figcaption>
            <strong>{t("landing.brick_title")}</strong>
            <span>{t("landing.brick_caption")}</span>
          </figcaption>
        </figure>
      </main>

      <footer className="landing-foot">
        <span>{t("landing.demo_prompt")}</span>
        <button className="link" disabled={busy} onClick={() => void demo()}>
          {t("session.continue_demo")}
        </button>
        {error && <p role="alert" className="err">{error}</p>}
      </footer>
    </div>
  );
}
