export const SITE_ID = "mumbai-one-room";
export const TARGET_BRICKS = 1000;
export const STARTING_BRICKS = 650;
export const MAX_NOTE = 160;
export const MAX_AUTHOR = 24;
export const MAX_DELIVERY = 100000;

type TextKind = "note" | "task";
type EventDetails = { kind: "delivery"; value: number } | { kind: TextKind; value: string };

export type SiteEvent = EventDetails & {
  id: string;
  author: string;
  timestamp: number;
};

export function encodeEvent(event: SiteEvent): string {
  return JSON.stringify(["D1", SITE_ID, event.id, event.kind, event.value, event.author, event.timestamp])
    .replace(/[^\x20-\x7e]/g, (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

export function decodeEvent(raw: string): SiteEvent {
  if (raw.length > 1500) throw new Error("This code contains too much data.");
  let parts: unknown;
  try {
    parts = JSON.parse(raw);
  } catch {
    throw new Error("This code isn’t a Doel update.");
  }
  if (!Array.isArray(parts) || parts.length !== 7 || parts[0] !== "D1") {
    throw new Error("This code isn’t a Doel update.");
  }

  const [, site, id, kind, value, author, timestamp] = parts;
  if (site !== SITE_ID) throw new Error("This update belongs to a different site.");
  if (
    typeof id !== "string" || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id) ||
    typeof author !== "string" || !author.trim() || author.length > MAX_AUTHOR ||
    !Number.isSafeInteger(timestamp) || timestamp < 0 || timestamp > 8640000000000000
  ) {
    throw new Error("This update has invalid details.");
  }
  const shared = { id: id.toLowerCase(), author: author.trim(), timestamp };
  if (kind === "delivery" && Number.isSafeInteger(value) && value > 0 && value <= MAX_DELIVERY) {
    return { ...shared, kind, value };
  }
  if ((kind === "note" || kind === "task") && typeof value === "string" && value.trim() && value.length <= MAX_NOTE) {
    return { ...shared, kind, value: value.trim() };
  }
  throw new Error("This update has invalid details.");
}

export function addEvent(events: SiteEvent[], event: SiteEvent): SiteEvent[] {
  const id = event.id.toLowerCase();
  if (events.some((entry) => entry.id.toLowerCase() === id)) return events;
  return [...events, event];
}

export function bricksOnSite(events: SiteEvent[]): number {
  return events.reduce(
    (count, event) => count + (event.kind === "delivery" ? event.value : 0),
    STARTING_BRICKS,
  );
}
