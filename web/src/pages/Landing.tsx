import { Link, Navigate } from "react-router";

import { t } from "../i18n";
import { useSession } from "../session";

/** Public front page. Signed-in visitors go straight to their own page. */
export function LandingPage() {
  const { ready, me } = useSession();

  if (!ready) return <p className="loading">{t("common.loading")}</p>;
  if (me) return <Navigate to={me.role === "dealer" ? "/dealer" : "/charity"} replace />;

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
            <Link className="button" to="/start?role=dealer">{t("landing.dealer.cta")}</Link>
          </div>
        </section>

        <img className="cover-photo" src="/clay-bricks.jpg" alt={t("landing.brick_photo")} width="960" height="720" />
      </main>
    </div>
  );
}
