import type { MaterialRequirement } from "../types";

const ownerKey = "doel.site.owner";

interface SiteOwner {
  orgId: string;
  demo: boolean;
}

export interface SiteProject {
  orgId: string;
  id: string;
  country: string;
  taxonomyVersion: string;
  count: number;
  delivered: string[];
  reservations: { id: string; count: number }[];
  request?: { payload: MaterialRequirement; sent: boolean };
}

export function savedSiteOwner(): SiteOwner | null {
  try {
    const owner = JSON.parse(localStorage.getItem(ownerKey) ?? "null");
    return typeof owner?.orgId === "string" && typeof owner.demo === "boolean" ? owner : null;
  } catch {
    return null;
  }
}

export function rememberSiteOwner(owner: SiteOwner | null) {
  if (owner) {
    localStorage.setItem(ownerKey, JSON.stringify(owner));
  } else {
    try { localStorage.removeItem(ownerKey); } catch { /* storage is disabled */ }
  }
}

let database: Promise<IDBDatabase> | undefined;

function openDatabase() {
  database ??= new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open("doel-site", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("projects", { keyPath: "orgId" });
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  return database;
}

/** Count changes and their sourcing request share a record and transaction. */
export async function siteProject(
  orgId: string,
  update?: (existing: SiteProject | undefined) => SiteProject,
): Promise<SiteProject | undefined> {
  const db = await openDatabase();
  return new Promise((resolve, reject) => {
    const tx = db.transaction("projects", update ? "readwrite" : "readonly");
    const store = tx.objectStore("projects");
    const request = store.get(orgId);
    let project: SiteProject | undefined;

    request.onsuccess = () => {
      project = request.result;
      if (update) {
        try {
          project = update(project);
          store.put(project);
        } catch (error) {
          tx.abort();
          reject(error);
        }
      }
    };
    tx.oncomplete = () => resolve(project);
    tx.onabort = () => reject(tx.error ?? new Error("Site storage transaction aborted"));
    tx.onerror = () => reject(tx.error);
  });
}

export function updateSiteProject(orgId: string, update: (existing: SiteProject) => SiteProject) {
  return siteProject(orgId, (existing) => {
    if (!existing) throw new Error("No project is saved for this organization");
    return update(existing);
  });
}
