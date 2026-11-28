import { t } from "./i18n";

/** Demo pickup and site locations per country, matching the seeded offers. */
export const PLACES: Record<string, { key: string; lat: number; lon: number }[]> = {
  DE: [
    { key: "place.munich", lat: 48.1374, lon: 11.5755 },
    { key: "place.nuremberg", lat: 49.4521, lon: 11.0767 },
  ],
  IN: [
    { key: "place.mumbai_colaba", lat: 18.9067, lon: 72.8147 },
    { key: "place.mumbai_bandra", lat: 19.0596, lon: 72.8295 },
  ],
};

export const COUNTRIES = ["DE", "IN"] as const;

export function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "fulfilled" || status === "confirmed" || status === "active"
      ? "badge-ok"
      : status === "open" || status === "proposed"
        ? ""
        : "badge-wip";
  return <span className={`badge ${tone}`}>{t(`status.${status}`)}</span>;
}

export function errorText(err: unknown): string {
  if (err && typeof err === "object" && "detail" in err) return String((err as { detail: unknown }).detail);
  return err instanceof Error ? err.message : String(err);
}
