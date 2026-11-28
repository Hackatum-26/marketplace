import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api, ApiError } from "../api";
import { date, distance, lotPrice, money, newId, quantity, reason } from "../format";
import { t } from "../i18n";
import { useSession } from "../session";
import { PLACES, StatusBadge } from "../shared";
import type { BatchItemResult, Match, MaterialRequirement, Me, Taxonomy, Unit } from "../types";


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

  const current = requirements?.find((r) => r.id === selected) ?? null;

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
                className={`row-button${r.id === selected ? " selected" : ""}`}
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

      <section className="panel">
        {current ? (
          <Matches requirement={current} onReserved={load} />
        ) : (
          <p className="muted">{t("charity.pick_requirement")}</p>
        )}
      </section>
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
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [reserved, setReserved] = useState<Match[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setMatches(null);
    try {
      const [proposals, reservations] = await Promise.all([
        api<{ matches: Match[] }>(`/v1/requirements/${requirement.id}/matches`),
        api<{ matches: Match[] }>(`/v1/requirements/${requirement.id}/reservations`),
      ]);
      setMatches(proposals.matches);
      setReserved(reservations.matches);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : String(err));
    }
  }, [requirement.id]);

  // Reload when the requirement changes, including its fulfilment after a reservation.
  useEffect(() => {
    void load();
  }, [load, requirement.quantity_fulfilled?.value]);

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

      {error && <p className="err">{error}</p>}
      {matches === null && !error && <p className="muted">{t("common.loading")}</p>}
      {matches?.length === 0 && (
        <p className="muted">
          {requirement.status === "fulfilled" ? t("charity.fully_covered") : t("charity.no_matches")}
        </p>
      )}

      <div className="cards">
        {matches?.map((m, i) => (
          <MatchCard
            key={m.id}
            match={m}
            rank={i + 1}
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

function MatchCard({ match, rank, onReserved }: { match: Match; rank: number; onReserved: () => Promise<void> }) {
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
    <article className="card">
      <div className="card-head">
        <span className="rank">#{rank}</span>
        <span className="card-title">{offer?.item_spec.description || t(`taxonomy.${offer?.item_spec.category}`)}</span>
        <span className="score" title={t("match.score")}>
          {t("match.score_value", { score: Math.round(match.score * 100) })}
        </span>
      </div>
      <div className="facts">
        <span>{distance(match.distance_m)}</span>
        <span>{money(offer?.price)}</span>
        <span>{t("match.available", { quantity: quantity(offer?.quantity_available) })}</span>
      </div>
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
