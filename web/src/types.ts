// Mirrors backend/app/schemas.py (and so contract/openapi.yaml).

export type Unit = "m2" | "m3" | "kg" | "m" | "pcs" | "l";

export interface Quantity {
  value: number;
  unit: Unit;
}

/** Integer minor units (cents, paise) plus ISO 4217 code. Never a float. */
export interface Money {
  amount_minor: number;
  currency: string;
}

export interface GeoPoint {
  lat: number;
  lon: number;
}

export interface ItemSpec {
  id: string;
  taxonomy_version: string;
  category: string;
  attributes: Record<string, string | number | boolean>;
  quantity: Quantity;
  condition: "new" | "surplus" | "used" | "salvage";
  country_code: string;
  description?: string | null;
  photo_urls?: string[];
  source?: "manual" | "text_parse" | "photo_parse";
  confidence?: number | null;
}

export type RequirementStatus = "open" | "partially_matched" | "fulfilled" | "cancelled";

export interface MaterialRequirement {
  id: string;
  org_id: string;
  country_code: string;
  project_id?: string | null;
  item_spec: ItemSpec;
  quantity_required: Quantity;
  quantity_fulfilled?: Quantity | null;
  needed_by?: string | null;
  priority: number;
  location?: GeoPoint | null;
  max_price?: Money | null;
  status: RequirementStatus;
  created_at?: string | null;
  updated_at?: string | null;
}

export type OfferStatus = "draft" | "active" | "reserved" | "closed" | "expired";

export interface Offer {
  id: string;
  org_id: string;
  country_code: string;
  item_spec: ItemSpec;
  quantity_available: Quantity;
  quantity_reserved?: Quantity | null;
  price?: Money | null;
  pickup_location: GeoPoint;
  available_from?: string | null;
  available_until?: string | null;
  status: OfferStatus;
  created_at?: string | null;
  updated_at?: string | null;
}

/** An i18n code plus params — the API never sends prose. */
export interface MatchReason {
  code: string;
  params: Record<string, string | number>;
  weight?: number | null;
}

export type MatchStatus = "proposed" | "reserved" | "confirmed" | "declined" | "expired";

export interface Match {
  id: string;
  requirement_id: string;
  offer_id: string;
  offer?: Offer | null;
  score: number;
  distance_m?: number | null;
  reasons: MatchReason[];
  quantity_matched: Quantity;
  status: MatchStatus;
  expires_at?: string | null;
  created_at?: string | null;
}

export interface Me {
  org_id: string;
  role: "charity" | "dealer" | "admin";
  country_code?: string | null;
  org_name?: string | null;
  email?: string | null;
  anonymous: boolean;
}

export interface TaxonomyCategory {
  key: string;
  label_key: string;
  unit: Unit;
  parent?: string | null;
}

export interface Taxonomy {
  version: string;
  categories: TaxonomyCategory[];
}

export interface BatchItemResult {
  id: string;
  status: "created" | "updated" | "unchanged" | "rejected";
  error?: { code: string; message: string; i18n_key?: string | null } | null;
}
