import { t } from "./i18n";
import type { MatchReason, Money, Offer, Quantity, Unit } from "./types";

const UNIT_LABEL: Record<Unit, string> = { m2: "m²", m3: "m³", kg: "kg", m: "m", pcs: "pcs", l: "l" };

export function quantity(q: Quantity | null | undefined): string {
  if (!q) return "—";
  const n = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(q.value);
  return `${n} ${UNIT_LABEL[q.unit]}`;
}

/** Money is stored in minor units; formatting is the display layer's job. */
export function money(m: Money | null | undefined): string {
  if (!m) return t("offer.donation");
  return new Intl.NumberFormat(undefined, { style: "currency", currency: m.currency }).format(
    m.amount_minor / 100,
  );
}

/** A price is for the whole listed lot, so say which lot — "€90.00 for 2,000 kg". */
export function lotPrice(offer: Offer | null | undefined): string {
  if (!offer?.price) return t("offer.donation");
  return t("offer.price_for_lot", { price: money(offer.price), quantity: quantity(offer.quantity_available) });
}

export function distance(meters: number | null | undefined): string {
  if (meters == null) return "—";
  return meters < 1000 ? `${meters} m` : `${(meters / 1000).toFixed(1)} km`;
}

export function date(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { dateStyle: "medium" });
}

export function reason(r: MatchReason): string {
  const params = { ...r.params };
  if (typeof params.date === "string") params.date = date(params.date);
  // Vehicle keys come from contract/delivery/*.json; show a label, or the key
  // itself for a vehicle added there without one.
  if (typeof params.vehicle === "string") {
    const label = t(`vehicle.${params.vehicle}`);
    params.vehicle = label === `vehicle.${params.vehicle}` ? params.vehicle.replace(/_/g, " ") : label;
  }
  let code = r.code;
  // "split with 0 other requests" reads wrong; pick the variant that fits.
  if (code === "planned_share") {
    if (params.shared_with === 0) code = "planned_share_alone";
    else if (params.shared_with === 1) code = "planned_share_one";
  }
  return t(`match.reason.${code}`, params);
}

export function newId(): string {
  return crypto.randomUUID();
}
