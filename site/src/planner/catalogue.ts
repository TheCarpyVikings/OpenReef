/*
 * The shape of catalogue/catalogue.json, as far as the planner reads it.
 * The file itself is the single source of truth; see catalogue/README.md.
 */

export interface BuyEntry {
  shop: string;
  url: string;
  price: number;
  pack: number;
  checked: string;
  currency?: string;
  note?: string;
}

export interface Part {
  name: string;
  spec: string;
  kit?: string;
  buy: BuyEntry[];
  contains?: Record<string, number>;
  to_price?: boolean;
  status?: string;
  /** The listings are the same part in different packs: buy the cheapest mix. */
  cheapest_mix?: boolean;
}

export interface Material {
  name: string;
  spec: string;
  buy: BuyEntry[];
  grams_per_pack: number;
}

export interface Print {
  name: string;
  material: string;
  colour: string;
  grams_estimate: number;
  /** What grams_estimate weighs when it isn't the whole print, e.g. one test tile. */
  grams_per?: string;
  status: string;
  inlay?: string;
  note?: string;
}

export interface PartLine {
  part: string;
  qty?: number;
  shared?: boolean;
  uses?: Record<string, number>;
  /** Counts only when the build has at least one of these modules. */
  with?: string[];
  /** Counts only when the build has none of these modules. */
  without?: string[];
  /** What this module uses the part for, shown on the buy line. */
  note?: string;
}

export interface PrintLine {
  print: string;
  qty?: number;
  from_layout?: boolean;
}

export type Role = "pick" | "pulled-in" | "always";

export interface Module {
  name: string;
  summary: string;
  role: Role;
  counted?: boolean;
  needs: string[];
  capacity?: Record<string, number>;
  parts: PartLine[];
  prints: PrintLine[];
}

export interface Catalogue {
  version: number;
  updated: string;
  region: string;
  currency: string;
  parts: Record<string, Part>;
  materials: Record<string, Material>;
  prints: Record<string, Print>;
  modules: Record<string, Module>;
}
