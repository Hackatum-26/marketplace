import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../api";
import { date, distance, lotPrice, money, newId, quantity, reason } from "../format";
import { t } from "../i18n";
import { useSession } from "../session";
import { COUNTRIES, PLACES, StatusBadge, errorText } from "../shared";
import type { ItemSpec, Match, Me, Offer, Taxonomy, Unit } from "../types";

interface ParseResult {
  item_spec: ItemSpec | null;
  problems: { code: string; detail: string }[];
  needs_review: boolean;
  confidence: number;
  suggested_categories: { category: string; score: number }[];
}

export function DealerPage() {
  const { me } = useSession();
  const [offers, setOffers] = useState<Offer[] | null>(null);
  const [reservations, setReservations] = useState<Match[] | null>(null);
  const [demand, setDemand] = useState<Record<string, Match[] | null>>({});
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [mine, reserved] = await Promise.all([
        api<{ offers: Offer[] }>("/v1/offers"),
        api<{ matches: Match[] }>("/v1/reservations"),
      ]);
      setOffers(mine.offers);
      setReservations(reserved.matches);
      // Who could use each active listing (reverse matching). One request per
      // listing; a failure only hides that listing's demand.
      const active = mine.offers.filter((o) => o.status === "active");
      const found = await Promise.all(
        active.map((o) =>
          api<{ matches: Match[] }>(`/v1/offers/${o.id}/matches`)
            .then((b) => [o.id, b.matches] as const)
            .catch(() => [o.id, null] as const),
        ),
      );
      setDemand(Object.fromEntries(found));
      setError(null);
    } catch (err) {
      setError(errorText(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const waiting = reservations?.filter((m) => m.status === "reserved") ?? [];

  return (
    <div className="split">
      <section className="panel">
        <div className="panel-head">
          <h2>{t("dealer.listings")}</h2>
          <button className="secondary" onClick={() => setAdding((a) => !a)}>
            {adding ? t("common.cancel") : t("dealer.new_listing")}
          </button>
        </div>

        {adding && me && (
          <NewListing
            me={me}
            onCreated={async () => {
              setAdding(false);
              await load();
            }}
          />
        )}

        {error && <p className="err">{error}</p>}
        {offers === null && !error && <p className="muted">{t("common.loading")}</p>}
        {offers?.length === 0 && <p className="muted">{t("dealer.no_listings")}</p>}

        <ul className="list">
          {offers?.map((o) => (
            <li key={o.id} className="listing">
              <span className="row-title">
                {o.item_spec.description || t(`taxonomy.${o.item_spec.category}`)}
              </span>
              <span className="row-meta">
                {t("dealer.listed_reserved", {
                  listed: quantity(o.quantity_available),
                  reserved: quantity(o.quantity_reserved ?? { value: 0, unit: o.quantity_available.unit }),
                })}
                {" · "}
                {money(o.price)}
                {o.available_until ? ` · ${t("dealer.until", { date: date(o.available_until) })}` : ""}
              </span>
              <StatusBadge status={o.status} />
              {o.status === "active" && <Demand offer={o} matches={demand[o.id]} />}
            </li>
          ))}
        </ul>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>{t("dealer.reservations")}</h2>
          {waiting.length > 0 && (
            <span className="badge badge-wip">{t("dealer.waiting", { n: waiting.length })}</span>
          )}
        </div>
        {reservations?.length === 0 && <p className="muted">{t("dealer.no_reservations")}</p>}
        <div className="cards">
          {reservations?.map((m) => (
            <Reservation key={m.id} match={m} onConfirmed={load} />
          ))}
        </div>
      </section>
    </div>
  );
}

/** Open requirements this listing could serve, best fit first. Other orgs'
 * requirements are never sent, only how much each could take and how far
 * away it is; the reason strings are worded for charities, so facts only. */
function Demand({ offer, matches }: { offer: Offer; matches: Match[] | null | undefined }) {
  const [open, setOpen] = useState(false);
  if (matches === undefined) return null;
  if (matches === null) return <p className="demand hint">{t("dealer.demand_unavailable")}</p>;
  if (matches.length === 0) return <p className="demand hint">{t("dealer.demand_none")}</p>;

  // Requests can add up to more than the listing; say how much of *this*
  // listing would go, so the headline never overstates it.
  const wanted = matches.reduce((sum, m) => sum + m.quantity_matched.value, 0);
  const left = offer.quantity_available.value - (offer.quantity_reserved?.value ?? 0);
  const total = Math.min(wanted, left);
  const unit = matches[0].quantity_matched.unit;
  return (
    <div className="demand">
      <button className="link" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        {t(matches.length === 1 ? "dealer.demand_one" : "dealer.demand_many", {
          n: matches.length,
          quantity: quantity({ value: total, unit }),
        })}
      </button>
      {open && (
        <ol className="demand-list">
          {matches.map((m) => {
            const pickup = m.reasons.find((r) => r.code === "delivery_estimate");
            return (
              <li key={m.id}>
                <span>{t("dealer.demand_takes", { quantity: quantity(m.quantity_matched) })}</span>
                <span>{distance(m.distance_m)}</span>
                {pickup && <span>{reason(pickup)}</span>}
                <span className="score">{t("match.score_value", { score: Math.round(m.score * 100) })}</span>
              </li>
            );
          })}
        </ol>
      )}
      {open && <p className="hint">{t("dealer.demand_hint", { listed: quantity(offer.quantity_available) })}</p>}
    </div>
  );
}

function Reservation({ match, onConfirmed }: { match: Match; onConfirmed: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await api(`/v1/matches/${match.id}/confirm`, { method: "POST" });
      await onConfirmed();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="card">
      <div className="card-head">
        <span className="card-title">
          {match.offer?.item_spec.description || t(`taxonomy.${match.offer?.item_spec.category}`)}
        </span>
        <StatusBadge status={match.status} />
      </div>
      <div className="facts">
        <span>{t("dealer.reserved_qty", { quantity: quantity(match.quantity_matched) })}</span>
        <span>{lotPrice(match.offer)}</span>
      </div>
      {match.status === "reserved" && (
        <div>
          <button className="primary" disabled={busy} onClick={() => void confirm()}>
            {t("dealer.confirm")}
          </button>
        </div>
      )}
      {error && <p className="err">{error}</p>}
    </article>
  );
}

export function NewListing({ me, onCreated }: { me: Me; onCreated: () => Promise<void> }) {
  const [country, setCountry] = useState(me.country_code === "IN" ? "IN" : "DE");
  const [taxonomy, setTaxonomy] = useState<Taxonomy | null>(null);
  const [currency, setCurrency] = useState("EUR");
  const [text, setText] = useState("");
  const [parsed, setParsed] = useState<ParseResult | null>(null);
  const [category, setCategory] = useState("");
  const [amount, setAmount] = useState("");
  const [description, setDescription] = useState("");
  const [donation, setDonation] = useState(false);
  const [price, setPrice] = useState("");
  const [place, setPlace] = useState(0);
  const [until, setUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setTaxonomy(null);
    setPlace(0);
    void Promise.all([
      api<Taxonomy>(`/v1/taxonomy?country=${country}`),
      api<{ currency: string }>(`/v1/regions/${country}`),
    ]).then(([tax, region]) => {
      setTaxonomy(tax);
      setCurrency(region.currency);
      setCategory((current) =>
        tax.categories.some((c) => c.key === current) ? current : (tax.categories[0]?.key ?? ""),
      );
    });
  }, [country]);

  const unit: Unit | undefined = taxonomy?.categories.find((c) => c.key === category)?.unit;

  async function prefill() {
    setBusy(true);
    setError(null);
    try {
      const result = await api<ParseResult>("/v1/intake:parse", {
        method: "POST",
        body: { text, country_code: country },
      });
      setParsed(result);
      const spec = result.item_spec;
      const best = spec?.category ?? result.suggested_categories[0]?.category;
      if (best) setCategory(best);
      if (spec) setAmount(String(spec.quantity.value));
      setDescription(spec?.description || text);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!taxonomy || !unit) return;
    setBusy(true);
    setError(null);
    const qty = { value: Number(amount), unit };
    const { lat, lon } = PLACES[country][place];
    const draft = parsed?.item_spec?.category === category ? parsed.item_spec : null;
    const offer: Offer = {
      id: newId(),
      org_id: me.org_id,
      country_code: country,
      item_spec: {
        id: draft?.id ?? newId(),
        taxonomy_version: taxonomy.version,
        category,
        attributes: draft?.attributes ?? {},
        quantity: qty,
        condition: draft?.condition ?? "surplus",
        country_code: country,
        description: description.trim() || null,
        source: draft ? "text_parse" : "manual",
        confidence: draft ? parsed?.confidence : null,
      },
      quantity_available: qty,
      // Minor units: both supported currencies have two decimal places.
      price: donation ? null : { amount_minor: Math.round(Number(price) * 100), currency },
      pickup_location: { lat, lon },
      available_until: until ? new Date(`${until}T23:59:59Z`).toISOString() : null,
      status: "active",
    };
    try {
      await api("/v1/offers", { method: "POST", body: offer });
      await onCreated();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack new-item" onSubmit={submit}>
      <label>
        <span>{t("dealer.describe")}</span>
        <textarea
          rows={2}
          value={text}
          placeholder={t("dealer.describe_placeholder")}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <div>
        <button type="button" className="secondary" disabled={busy || !text.trim()} onClick={() => void prefill()}>
          {t("dealer.prefill")}
        </button>
      </div>
      {parsed && (
        <div className="hint">
          {t("dealer.parsed", { confidence: Math.round(parsed.confidence * 100) })}
          {parsed.needs_review && ` ${t("dealer.check_fields")}`}
          {parsed.problems.length > 0 && (
            <ul className="problems">
              {parsed.problems.map((p, i) => (
                <li key={i}>{p.detail}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="row-2">
        <label>
          <span>{t("form.country")}</span>
          <select value={country} onChange={(e) => setCountry(e.target.value)}>
            {COUNTRIES.map((c) => (
              <option key={c} value={c}>
                {t(`country.${c}`)}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>{t("form.pickup")}</span>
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
      <label>
        <span>{t("form.description")}</span>
        <input value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <div className="row-2">
        <label>
          <span>
            {t("form.quantity")} {unit ? `(${unit})` : ""}
          </span>
          <input type="number" min="0" step="any" required value={amount} onChange={(e) => setAmount(e.target.value)} />
        </label>
        <label>
          <span>{t("form.available_until")}</span>
          <input type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
        </label>
      </div>
      <div className="row-2">
        <label>
          <span>{t("form.price", { currency })}</span>
          <input
            type="number"
            min="0"
            step="0.01"
            required={!donation}
            disabled={donation}
            value={donation ? "" : price}
            onChange={(e) => setPrice(e.target.value)}
          />
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={donation} onChange={(e) => setDonation(e.target.checked)} />
          <span>{t("form.donation")}</span>
        </label>
      </div>
      <button type="submit" className="primary" disabled={busy || !unit}>
        {t("dealer.publish")}
      </button>
      {error && <p className="err">{error}</p>}
    </form>
  );
}
