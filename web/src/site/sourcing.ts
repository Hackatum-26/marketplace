import { api } from "../api";
import { newId } from "../format";
import type { BatchItemResult, GeoPoint, Match, MaterialRequirement, Quantity } from "../types";
import { siteProject, type SiteProject } from "./storage";

export const category = "brick.clay.solid";
export const needed = 1000;
export const locations: Record<string, GeoPoint> = {
  IN: { lat: 19.076, lon: 72.8777 },
  DE: { lat: 48.1374, lon: 11.5755 },
};

export function bricks(value: number): Quantity {
  return { value, unit: "pcs" };
}

export function makeRequirement(project: SiteProject, shortfall: number): MaterialRequirement {
  const qty = bricks(shortfall);
  return {
    id: newId(),
    org_id: project.orgId,
    project_id: project.id,
    country_code: project.country,
    item_spec: {
      id: newId(),
      taxonomy_version: project.taxonomyVersion,
      country_code: project.country,
      category,
      condition: "surplus",
      attributes: {},
      quantity: qty,
    },
    quantity_required: qty,
    priority: 1,
    status: "open",
    location: locations[project.country],
  };
}

async function sendPending(orgId: string) {
  const project = await siteProject(orgId);
  const request = project?.request;
  if (!project || !request || request.sent) return project;

  // A previous attempt may have succeeded even if the response was lost.
  // Read back first so a replay cannot overwrite a reservation made in Exchange.
  const { requirements } = await api<{ requirements: MaterialRequirement[] }>("/v1/requirements");
  if (!requirements.some((item) => item.id === request.payload.id)) {
    const { results } = await api<{ results: BatchItemResult[] }>("/v1/requirements:batch", {
      method: "POST",
      body: { requirements: [request.payload] },
    });
    const result = results.find((item) => item.id === request.payload.id);
    if (!result || result.status === "rejected") {
      throw new Error(result?.error?.message);
    }
  }

  return siteProject(orgId, (current) => {
    const latest = current ?? project;
    if (latest.request?.payload.id !== request.payload.id) return latest;
    return { ...latest, request: { ...request, sent: true } };
  });
}

export function syncSite(orgId: string) {
  // Serialize the read-back and push across open tabs when Web Locks is available.
  return navigator.locks
    ? navigator.locks.request(`doel-site-sync:${orgId}`, () => sendPending(orgId))
    : sendPending(orgId);
}

export async function exchangeStatus(id: string): Promise<{ matches: Match[]; reservations: Match[] }> {
  const root = `/v1/requirements/${id}`;
  const [proposals, held] = await Promise.all([
    api<{ matches: Match[] }>(`${root}/matches`),
    api<{ matches: Match[] }>(`${root}/reservations`),
  ]);

  return { matches: proposals.matches, reservations: held.matches };
}
