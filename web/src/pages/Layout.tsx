import { NavLink, Navigate, Outlet, useLocation } from "react-router";

import { t } from "../i18n";
import { useSession } from "../session";

/** Pages behind sign-in: anyone without a session is sent to /login. */
export function Layout() {
  const { ready, me, signOut } = useSession();
  const location = useLocation();

  if (!ready) return <p className="loading">{t("common.loading")}</p>;
  if (!me) return <Navigate to="/login" replace state={{ from: location.pathname }} />;

  const isDealer = me.role === "dealer" || me.role === "admin";
  const isCharity = me.role === "charity" || me.role === "admin";

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-name">{t("app.name")}</span>
          <nav>
            {isCharity && <NavLink to="/charity">{t("nav.charity")}</NavLink>}
            {isDealer && <NavLink to="/dealer">{t("nav.dealer")}</NavLink>}
          </nav>
        </div>
        <div className="who">
          <span className="org">{me.org_name ?? t(`role.${me.role}`)}</span>
          {me.anonymous ? (
            <span className="badge badge-wip">{t("session.demo")}</span>
          ) : (
            <span className="muted">{me.email}</span>
          )}
          <button className="link" onClick={() => void signOut()}>
            {t("session.sign_out")}
          </button>
        </div>
      </header>
      <main>
        <Outlet />
      </main>
    </div>
  );
}

export function Home() {
  const { ready, me } = useSession();
  if (!ready) return <p className="loading">{t("common.loading")}</p>;
  if (!me) return <Navigate to="/login" replace />;
  return <Navigate to={me.role === "dealer" ? "/dealer" : "/charity"} replace />;
}
