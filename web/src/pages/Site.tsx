import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";

import { api } from "../api";
import { distance, lotPrice, newId, quantity, reason } from "../format";
import { t } from "../i18n";
import { useSession } from "../session";
import { offlineShellReady, saveOfflineShell } from "../site/offline";
import { bricks, exchangeStatus, locations, makeRequirement, needed, syncSite } from "../site/sourcing";
import { rememberSiteOwner, savedSiteOwner, siteProject, updateSiteProject, type SiteProject } from "../site/storage";
import type { Match, Me, Taxonomy } from "../types";
import "../site/site.css";

export function SitePage() {
  const { ready, me, unavailable } = useSession();
  const member = me?.role === "charity" || me?.role === "admin" ? me : null;
  const orgId = member?.org_id ?? (unavailable ? savedSiteOwner()?.orgId : null);

  return (
    <div className="site-shell">
      <header className="site-top">
        <strong>{t("site.name")}</strong>
        <Link to={member ? "/charity" : "/"}>{t("app.name")}</Link>
      </header>
      <main className="site-main">
        {orgId ? (
          <Workspace key={orgId} orgId={orgId} me={member} />
        ) : ready ? (
          <section className="site-panel site-intro">
            <h1>{t("site.materials")}</h1>
            <p>{t(me ? "site.charity_only" : "site.sign_in_first")}</p>
            {!me && <Link to="/login" state={{ from: "/site" }}>{t("session.sign_in")}</Link>}
          </section>
        ) : <p>{t("common.loading")}</p>}
      </main>
    </div>
  );
}

function pendingDelivery(project: SiteProject) {
  return project.reservations.filter((match) => !project.delivered.includes(match.id));
}

function outstanding(project: SiteProject) {
  const reserved = pendingDelivery(project).reduce((total, match) => total + match.count, 0);
  return Math.max(0, needed - project.count - reserved);
}

function Workspace({ orgId, me }: { orgId: string; me: Me | null }) {
  const [project, setProject] = useState<SiteProject | undefined>();
  const [loading, setLoading] = useState(true);
  const [offlineReady, setOfflineReady] = useState(false);
  const [online, setOnline] = useState(navigator.onLine);
  const [matches, setMatches] = useState<Match[]>([]);
  const [count, setCount] = useState("");
  const [busy, setBusy] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState("");
  const syncInFlight = useRef(false);
  const requestId = project?.request?.payload.id;
  const pending = Boolean(project?.request && !project.request.sent);
  const country = project?.country ?? me?.country_code ?? "IN";
  const canReachExchange = online && Boolean(me);

  useEffect(() => {
    let active = true;
    void siteProject(orgId)
      .then((saved) => { if (active) setProject(saved); })
      .catch(() => { if (active) setError(t("site.storage_error")); })
      .finally(() => { if (active) setLoading(false); });
    void offlineShellReady()
      .then((saved) => { if (active) setOfflineReady(saved); })
      .catch(() => {});
    return () => { active = false; };
  }, [orgId]);

  useEffect(() => {
    const check = () => setOnline(navigator.onLine);
    window.addEventListener("online", check);
    window.addEventListener("offline", check);
    return () => {
      window.removeEventListener("online", check);
      window.removeEventListener("offline", check);
    };
  }, []);

  useEffect(() => setCount(project ? String(project.count) : ""), [project?.count]);

  const refreshExchange = useCallback(async (id: string) => {
    const { matches: proposals, reservations } = await exchangeStatus(id);
    setProject(await updateSiteProject(orgId, (current) => ({
      ...current,
      reservations: reservations.map((match) => ({ id: match.id, count: match.quantity_matched.value })),
    })));
    setMatches(proposals.filter((match) => match.status === "proposed"));
  }, [orgId]);

  const sync = useCallback(async () => {
    if (!canReachExchange || !requestId || syncInFlight.current) return;
    syncInFlight.current = true;
    setSyncing(true);
    setError("");
    try {
      setProject(await syncSite(orgId));
      await refreshExchange(requestId);
    } catch (cause) {
      setError(cause instanceof TypeError ? t("site.exchange_unavailable") : t("site.sync_error"));
    } finally {
      syncInFlight.current = false;
      setSyncing(false);
    }
  }, [canReachExchange, orgId, requestId, refreshExchange]);

  useEffect(() => {
    if (!canReachExchange || !requestId) return;
    void sync();
    const onVisible = () => { if (document.visibilityState === "visible") void sync(); };
    document.addEventListener("visibilitychange", onVisible);
    // Some connectivity failures leave navigator.onLine true.
    const interval = pending ? window.setInterval(onVisible, 5000) : undefined;
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.clearInterval(interval);
    };
  }, [canReachExchange, pending, requestId, sync]);

  async function perform(action: () => Promise<void>, fallback: string) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (cause) {
      setError(cause instanceof Error && cause.message ? cause.message : t(fallback));
    } finally {
      setBusy(false);
    }
  }

  function saveProject() {
    if (!me || !locations[country]) return;
    void perform(async () => {
      const saved = project ?? await (async () => {
        const taxonomy = await api<Taxonomy>(`/v1/taxonomy?country=${country}`);
        return siteProject(orgId, (existing) => existing ?? {
          orgId,
          id: newId(),
          country,
          taxonomyVersion: taxonomy.version,
          count: 650,
          delivered: [],
          reservations: [],
        });
      })();
      rememberSiteOwner({ orgId, demo: me.anonymous });
      setProject(saved);
      await saveOfflineShell();
      setOfflineReady(true);
    }, "site.storage_error");
  }

  function updateCount(event: FormEvent) {
    event.preventDefault();
    const value = Number(count);
    if (!count || !Number.isSafeInteger(value) || value < 0) return;
    void perform(async () => {
      setProject(await updateSiteProject(orgId, (current) => ({ ...current, count: value })));
    }, "site.storage_error");
  }

  function queueShortage() {
    void perform(async () => {
      setProject(await updateSiteProject(orgId, (current) => {
        const shortfall = outstanding(current);
        if (current.request || !shortfall) return current;
        return { ...current, request: { payload: makeRequirement(current, shortfall), sent: false } };
      }));
    }, "site.storage_error");
  }

  function reserve(match: Match) {
    if (!requestId) return;
    void perform(async () => {
      const latest = await siteProject(orgId);
      const amount = latest ? Math.min(outstanding(latest), match.quantity_matched.value) : 0;
      if (!amount) return;
      try {
        await api<Match>(`/v1/matches/${match.id}/reserve`, {
          method: "POST",
          body: { quantity: bricks(amount) },
        });
      } catch (cause) {
        // A lost response can leave a real reservation. Refresh before offering a retry.
        await refreshExchange(requestId).catch(() => {});
        throw cause;
      }
      await refreshExchange(requestId);
    }, "site.sync_error");
  }

  function recordDelivery(matchId: string) {
    void perform(async () => {
      setProject(await updateSiteProject(orgId, (current) => {
        const delivery = pendingDelivery(current).find((match) => match.id === matchId);
        if (!delivery) return current;
        return { ...current, count: current.count + delivery.count, delivered: [...current.delivered, matchId] };
      }));
    }, "site.storage_error");
  }

  if (loading) return <p>{t("common.loading")}</p>;

  const onSite = project?.count ?? 0;
  const deliveries = project ? pendingDelivery(project) : [];
  const reserved = deliveries.reduce((total, item) => total + item.count, 0);
  const missing = Math.max(0, needed - onSite);
  const toSource = Math.max(0, missing - reserved);
  const connectionKey = canReachExchange ? "site.online" : "site.offline";
  const stats = [
    ["site.needed", needed], ["site.on_site", onSite], ["site.reserved", reserved], ["site.to_source", toSource],
  ] as const;

  return (
    <>
      <header className="site-heading">
        <div>
          <p>{t("site.project", { location: t(`site.location.${country}`) })}</p>
          <h1>{t("site.materials")}</h1>
        </div>
        <span className={`badge ${canReachExchange ? "badge-ok" : "badge-wip"}`}>{t(connectionKey)}</span>
      </header>
      {!project ? (
        <section className="site-panel site-intro">
          <h2>{t("site.prepare_heading")}</h2>
          <p>{t(locations[country] ? "site.prepare_detail" : "site.regions")}</p>
          <button className="primary" disabled={!canReachExchange || busy || !locations[country]} onClick={saveProject}>
            {t("site.save_offline")}
          </button>
        </section>
      ) : (
        <>
          <div className="site-readiness">
            <span className={`badge ${offlineReady ? "badge-ok" : "badge-wip"}`}>
              {t(offlineReady ? "site.offline_ready" : "site.offline_not_ready")}
            </span>
            {!offlineReady && canReachExchange && (
              <button className="secondary" disabled={busy} onClick={saveProject}>{t("site.save_offline")}</button>
            )}
          </div>
          <div className="site-grid">
            <aside className="site-panel site-task">
              <h2>{t("site.task")}</h2>
              <span className={`badge ${missing ? "badge-wip" : "badge-ok"}`}>
                {t(missing ? "site.blocked" : "site.ready")}
              </span>
              <p>{missing ? t("site.missing", { amount: quantity(bricks(missing)) }) : t("site.everything_here")}</p>
            </aside>
            <section className="site-panel site-material">
              <h2>{t("site.brick")}</h2>
              <dl className="site-stats">
                {stats.map(([label, value]) => (
                  <div key={label} className={label === "site.to_source" && value ? "site-short" : undefined}>
                    <dt>{t(label)}</dt><dd>{quantity(bricks(value))}</dd>
                  </div>
                ))}
              </dl>
              <form className="site-actions" onSubmit={updateCount}>
                <label>{t("site.count")}
                  <input type="number" inputMode="numeric" min={0} step={1} required
                    value={count} onChange={(event) => setCount(event.target.value)} />
                </label>
                <button className="primary" disabled={busy || count === String(onSite)}>{t("site.update_count")}</button>
              </form>
              <div className="site-actions">
                {!project.request && (
                  <button className="secondary" disabled={busy || !toSource} onClick={queueShortage}>
                    {t("site.queue")}
                  </button>
                )}
                {project.request && (
                  <button className="secondary" disabled={!canReachExchange || busy || syncing} onClick={() => void sync()}>
                    {t(pending ? "site.sync_now" : "site.refresh")}
                  </button>
                )}
              </div>
              <p role="status" className="site-status">{syncing ? t("site.syncing") : pending
                ? t("site.pending", { amount: quantity(project.request?.payload.quantity_required) })
                : t(project.request?.sent ? "site.synced" : "site.saved")}</p>
              {deliveries.map((delivery) => (
                <div key={delivery.id} className="site-delivery">
                  <strong>{t("site.awaiting_pickup", { amount: quantity(bricks(delivery.count)) })}</strong>
                  <button className="primary" disabled={busy} onClick={() => recordDelivery(delivery.id)}>
                    {t("site.record_delivery")}
                  </button>
                </div>
              ))}
              {canReachExchange && toSource > 0 && project.request?.sent && (
                <section className="site-matches">
                  <h2>{t("site.matches")}</h2>
                  {!matches.length && !syncing && <p>{t("site.no_matches")}</p>}
                  {matches.map((match) => (
                    <article key={match.id} className="site-match">
                      <strong>{quantity(bricks(Math.min(toSource, match.quantity_matched.value)))}</strong>
                      <p>{distance(match.distance_m)} · {lotPrice(match.offer)}</p>
                      {match.reasons.length > 0 && <p>{reason(match.reasons[0])}</p>}
                      <button className="secondary" disabled={busy || syncing}
                        onClick={() => reserve(match)}>{t("site.reserve")}</button>
                    </article>
                  ))}
                </section>
              )}
            </section>
          </div>
        </>
      )}
      {error && <p className="site-error" role="alert">{error}</p>}
    </>
  );
}
