import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { api, ApiError } from "../api";
import { MatchMap } from "../MatchMap";
import { date, distance, lotPrice, newId, quantity, reason } from "../format";
import { t } from "../i18n";
import { useSession } from "../session";
import { PLACES, StatusBadge } from "../shared";
import type { BatchItemResult, Match, MaterialRequirement, Me, Plan, Taxonomy, Unit } from "../types";


export function CharityPage() {
  const { me } = useSession();
  const [requirements, setRequirements] = useState<MaterialRequirement[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const body = await api<{ requirements: MaterialRequirement[] }>("/v1/requirements");
      setRequirements(body.requirements);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : String(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const current = requirements?.find((r) => r.id === selected)
    ?? requirements?.find((r) => r.status === "open" || r.status === "partially_matched")
    ?? requirements?.[0];

  return (
    <div className="split">
      <section className="panel">
        <div className="panel-head">
          <h2>{t("charity.requirements")}</h2>
          <button className="secondary" onClick={() => setAdding((a) => !a)}>
            {adding ? t("common.cancel") : t("charity.add_requirement")}
          </button>
        </div>

        {adding && me && (
          <NewRequirement
            me={me}
            onCreated={async (id) => {
              setAdding(false);
              await load();
              setSelected(id);
            }}
          />
        )}

        {error && <p className="err">{error}</p>}
        {requirements === null && !error && <p className="muted">{t("common.loading")}</p>}
        {requirements?.length === 0 && <p className="muted">{t("charity.no_requirements")}</p>}

        <ul className="list">
          {requirements?.map((r) => (
            <li key={r.id}>
              <button
                className={`row-button${r.id === current?.id ? " selected" : ""}`}
                aria-pressed={r.id === current?.id}
                onClick={() => setSelected(r.id)}
              >
                <span className="row-title">{t(`taxonomy.${r.item_spec.category}`)}</span>
                <span className="row-meta">
                  {quantity(r.quantity_fulfilled ?? { value: 0, unit: r.quantity_required.unit })}{" "}
                  / {quantity(r.quantity_required)}
                </span>
                <StatusBadge status={r.status} />
              </button>
            </li>
          ))}
        </ul>
      </section>

      {current && (
        <section className="panel">
          <Matches key={current.id} requirement={current} onReserved={load} />
        </section>
      )}
    </div>
  );
}

function Matches({
  requirement,
  onReserved,
}: {
  requirement: MaterialRequirement;
  onReserved: () => Promise<void>;
}) {
  // The plan (matcher v2) is the default view; "all" is the v1 ranked list.
  const [view, setView] = useState<"plan" | "all">("plan");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [reserved, setReserved] = useState<Match[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The card whose route the map highlights (hovered card or clicked pin).
  const [activeId, setActiveId] = useState<string | null>(null);

  useEffect(() => setView("plan"), [requirement.id]);

  const pick = useCallback((matchId: string) => {
    setActiveId(matchId);
    document.getElementById(`match-${matchId}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, []);

  const load = useCallback(async () => {
    setMatches(null);
    setPlan(null);
    try {
      const [proposals, reservations] = await Promise.all([
        view === "plan"
          ? api<Plan>(`/v1/requirements/${requirement.id}/plan`)
          : api<{ matches: Match[] }>(`/v1/requirements/${requirement.id}/matches`).then((b) => ({
              ...b,
              plan: null,
            })),
        api<{ matches: Match[] }>(`/v1/requirements/${requirement.id}/reservations`),
      ]);
      setPlan("plan" in proposals ? null : proposals);
      setMatches(proposals.matches);
      setReserved(reservations.matches);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : String(err));
    }
  }, [requirement.id, view]);

  // Reload when the requirement changes, including its fulfilment after a reservation.
  useEffect(() => {
    void load();
  }, [load, requirement.quantity_fulfilled?.value]);

  // A requirement reserves from an offer once (the match id is per pair).
  // The plan already skips reserved pairs; the v1 list still returns them as
  // proposals, which would 409, so leave those out here too.
  // Memoised: the map keys its route requests on this array.
  const shown = useMemo(() => {
    const reservedIds = new Set(reserved.map((m) => m.id));
    return matches?.filter((m) => m.status === "proposed" && !reservedIds.has(m.id)) ?? null;
  }, [matches, reserved]);
  const unit = requirement.quantity_required.unit;
  const planCovered = shown?.reduce((sum, m) => sum + m.quantity_matched.value, 0) ?? 0;
  const planNeeded = plan ? plan.quantity_covered.value + plan.quantity_outstanding.value : 0;
  const planShort = Math.max(0, planNeeded - planCovered);
  const shared = shown?.some((m) =>
    m.reasons.some((r) => r.code === "planned_share" && Number(r.params.shared_with) > 0),
  );

  async function reserveAll() {
    if (!shown) return;
    setBusy(true);
    setError(null);
    try {
      // One at a time: each reservation changes what the next may take.
      for (const m of shown) {
        await api(`/v1/matches/${m.id}/reserve`, { method: "POST", body: { quantity: m.quantity_matched } });
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
      await onReserved();
      await load();
    }
  }

  return (
    <>
      <div className="panel-head">
        <h2>{t(`taxonomy.${requirement.item_spec.category}`)}</h2>
        <StatusBadge status={requirement.status} />
      </div>
      <p className="muted">
        {t("charity.needs", {
          needed: quantity(requirement.quantity_required),
          covered: quantity(requirement.quantity_fulfilled ?? { value: 0, unit: requirement.quantity_required.unit }),
        })}
        {requirement.needed_by ? ` · ${t("charity.needed_by", { date: date(requirement.needed_by) })}` : ""}
      </p>

      {reserved.length > 0 && (
        <div className="reserved">
          <h3>{t("charity.reserved_heading")}</h3>
          <ul className="list">
            {reserved.map((m) => (
              <li key={m.id} className="reserved-row">
                <span className="row-title">
                  {m.offer?.item_spec.description || t(`taxonomy.${m.offer?.item_spec.category}`)}
                </span>
                <span className="row-meta">
                  {quantity(m.quantity_matched)} · {lotPrice(m.offer)}
                </span>
                <StatusBadge status={m.status} />
              </li>
            ))}
          </ul>
          {reserved.some((m) => m.status === "reserved") && (
            <p className="hint">{t("charity.awaiting_dealer")}</p>
          )}
        </div>
      )}

      {view === "plan" && plan && shown && shown.length > 0 && (
        <div className="plan-summary">
          <h3>{t("charity.plan_heading")}</h3>
          <p>
            {shown.length === 1
              ? t("charity.plan_covers_one", {
                  covered: quantity({ value: planCovered, unit }),
                  needed: quantity({ value: planNeeded, unit }),
                })
              : t("charity.plan_covers", {
                  count: shown.length,
                  covered: quantity({ value: planCovered, unit }),
                  needed: quantity({ value: planNeeded, unit }),
                })}
          </p>
          {planShort > 1e-6 && (
            <p className="plan-short">
              {t("charity.plan_short", { outstanding: quantity({ value: planShort, unit }) })}
            </p>
          )}
          {shared && <p className="hint">{t("charity.plan_fair")}</p>}
          <div className="plan-actions">
            <button className="primary" onClick={reserveAll} disabled={busy}>
              {t("charity.reserve_plan")}
            </button>
            <button className="secondary" onClick={() => setView("all")} disabled={busy}>
              {t("charity.show_all")}
            </button>
          </div>
        </div>
      )}

      {view === "all" && (
        <div className="panel-head plan-actions">
          <h3>{t("charity.all_heading")}</h3>
          <button className="secondary" onClick={() => setView("plan")}>
            {t("charity.show_plan")}
          </button>
        </div>
      )}

      {error && <p className="err">{error}</p>}
      {shown === null && !error && <p className="muted">{t("common.loading")}</p>}
      {shown?.length === 0 && (
        <>
          <p className="muted">
            {requirement.status === "fulfilled" ? t("charity.fully_covered") : t("charity.no_matches")}
          </p>
          {view === "plan" && requirement.status !== "fulfilled" && (
            <button className="secondary" onClick={() => setView("all")}>
              {t("charity.show_all")}
            </button>
          )}
        </>
      )}

      {requirement.location && shown && shown.length > 0 && (
        <MatchMap site={requirement.location} matches={shown} activeId={activeId} onPick={pick} />
      )}

      <div className="cards">
        {shown?.map((m, i) => (
          <MatchCard
            key={m.id}
            match={m}
            rank={i + 1}
            active={m.id === activeId}
            onFocus={() => setActiveId(m.id)}
            onReserved={async () => {
              await onReserved();
              await load();
            }}
          />
        ))}
      </div>
    </>
  );
}

function MatchCard({
  match,
  rank,
  active,
  onFocus,
  onReserved,
}: {
  match: Match;
  rank: number;
  active: boolean;
  onFocus: () => void;
  onReserved: () => Promise<void>;
}) {
  const [amount, setAmount] = useState(String(match.quantity_matched.value));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const offer = match.offer;

  async function reserve(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/v1/matches/${match.id}/reserve`, {
        method: "POST",
        body: { quantity: { value: Number(amount), unit: match.quantity_matched.unit } },
      });
      await onReserved();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article
      id={`match-${match.id}`}
      className={`card${active ? " card-active" : ""}`}
      onMouseEnter={onFocus}
      onFocus={onFocus}
    >
      <div className="card-head">
        <span className="rank">#{rank}</span>
        <span className="card-title">{offer?.item_spec.description || t(`taxonomy.${offer?.item_spec.category}`)}</span>
        <span className="score" title={t("match.score")}>
          {t("match.score_value", { score: Math.round(match.score * 100) })}
        </span>
      </div>
      <dl className="offer-facts">
        <div><dt>{t("match.quantity")}</dt><dd>{quantity(match.quantity_matched)}</dd></div>
        <div><dt>{t("match.pickup_distance")}</dt><dd>{distance(match.distance_m)}</dd></div>
        <div><dt>{t("match.lot_price")}</dt><dd>{offer ? lotPrice(offer) : "—"}</dd></div>
        <div><dt>{t("match.pickup_until")}</dt><dd>{date(offer?.available_until)}</dd></div>
      </dl>
      <ul className="reasons">
        {match.reasons.map((r) => (
          <li key={r.code}>{reason(r)}</li>
        ))}
      </ul>
      {match.status === "proposed" ? (
        <form className="reserve" onSubmit={reserve}>
          <input
            type="number"
            min="0"
            step="any"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            aria-label={t("match.quantity")}
          />
          <span className="unit">{match.quantity_matched.unit}</span>
          <button type="submit" className="primary" disabled={busy}>
            {t("match.reserve")}
          </button>
        </form>
      ) : (
        <StatusBadge status={match.status} />
      )}
      {error && <p className="err">{error}</p>}
    </article>
  );
}

export function NewRequirement({ me, onCreated }: { me: Me; onCreated: (id: string) => Promise<void> }) {
  const [country, setCountry] = useState(me.country_code === "DE" ? "DE" : "IN");
  const [taxonomy, setTaxonomy] = useState<Taxonomy | null>(null);
  const [category, setCategory] = useState("");
  const [amount, setAmount] = useState("");
  const [place, setPlace] = useState(0);
  const [neededBy, setNeededBy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setTaxonomy(null);
    setPlace(0);
    void api<Taxonomy>(`/v1/taxonomy?country=${country}`).then((tax) => {
      setTaxonomy(tax);
      setCategory(tax.categories[0]?.key ?? "");
    });
  }, [country]);

  const unit: Unit | undefined = taxonomy?.categories.find((c) => c.key === category)?.unit;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!taxonomy || !unit) return;
    setBusy(true);
    setError(null);
    const qty = { value: Number(amount), unit };
    const { lat, lon } = PLACES[country][place];
    const id = newId();
    try {
      const body = await api<{ results: BatchItemResult[] }>("/v1/requirements:batch", {
        method: "POST",
        body: {
          requirements: [
            {
              id,
              org_id: me.org_id,
              country_code: country,
              item_spec: {
                id: newId(),
                taxonomy_version: taxonomy.version,
                category,
                attributes: {},
                quantity: qty,
                condition: "surplus",
                country_code: country,
              },
              quantity_required: qty,
              location: { lat, lon },
              needed_by: neededBy ? new Date(neededBy).toISOString() : null,
              priority: 1,
            },
          ],
        },
      });
      const [result] = body.results;
      if (result.status === "rejected") throw new Error(result.error?.message ?? "rejected");
      await onCreated(id);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack new-item" onSubmit={submit}>
      <div className="row-2">
        <label>
          <span>{t("form.country")}</span>
          <select value={country} onChange={(e) => setCountry(e.target.value)}>
            <option value="DE">{t("country.DE")}</option>
            <option value="IN">{t("country.IN")}</option>
          </select>
        </label>
        <label>
          <span>{t("form.location")}</span>
          <select value={place} onChange={(e) => setPlace(Number(e.target.value))}>
            {PLACES[country].map((p, i) => (
              <option key={p.key} value={i}>
                {t(p.key)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label>
        <span>{t("form.category")}</span>
        <select value={category} onChange={(e) => setCategory(e.target.value)} disabled={!taxonomy}>
          {taxonomy?.categories.map((c) => (
            <option key={c.key} value={c.key}>
              {t(c.label_key)}
            </option>
          ))}
        </select>
      </label>
      <div className="row-2">
        <label>
          <span>
            {t("form.quantity")} {unit ? `(${unit})` : ""}
          </span>
          <input type="number" min="0" step="any" required value={amount} onChange={(e) => setAmount(e.target.value)} />
        </label>
        <label>
          <span>{t("form.needed_by")}</span>
          <input type="date" value={neededBy} onChange={(e) => setNeededBy(e.target.value)} />
        </label>
      </div>
      <button type="submit" className="primary" disabled={busy || !unit}>
        {t("charity.create_requirement")}
      </button>
      {error && <p className="err">{error}</p>}
    </form>
  );
}
