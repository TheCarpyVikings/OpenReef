/*
 * The build guide's logic: a plan (from the planner's own logic) and the guide
 * content in, the chapters and steps this build needs out. Pure, no React, no DOM.
 *
 * The content format is site/src/guide/FORMAT.md. tests/test_guide.mjs imports
 * this file straight into Node, so it must stay erasable TypeScript: no enums,
 * no namespaces, no parameter properties.
 */

import type { Catalogue } from "../planner/catalogue.ts";
import type { Plan } from "../planner/plan.ts";

/* ------------------------------------------------------------ the format */

export interface Need {
  part?: string;
  print?: string;
  qty: number;
}

export interface Step {
  id: string;
  title: string;
  text: string;
  show_for?: string[];
  image?: string;
  alt?: string;
  caption?: string;
  warning?: string;
  check?: string;
}

export interface Chapter {
  id: string;
  order: number;
  title: string;
  show_for: string[];
  repeat_for: string | null;
  status: "tested" | "in-test";
  intro: string;
  time_minutes: number | null;
  tools: string[];
  you_need: Need[];
  steps: Step[];
}

export interface GuideFile {
  schema: number;
  updated: string;
  chapters: Chapter[];
}

/* ------------------------------------------------------------- the guide */

export interface NeedLine {
  kind: "part" | "print";
  id: string;
  name: string;
  /** Per-unit qty × the chapter's units. */
  qty: number;
}

export interface GuideChapter {
  id: string;
  order: number;
  title: string;
  status: "tested" | "in-test";
  intro: string;
  time_minutes: number | null;
  tools: string[];
  /** The module this chapter repeats for, or null. */
  repeatFor: string | null;
  /** How many times to do it: the repeat module's count, else 1. */
  units: number;
  /** One label per unit, e.g. "Pump 1"; ["Done"] for a chapter done once. */
  unitLabels: string[];
  needs: NeedLine[];
  steps: Step[];
}

/** The plan's module counts, by module id. */
export function moduleCounts(plan: Plan): Map<string, number> {
  return new Map(plan.modules.map((m) => [m.id, m.count]));
}

/** `show_for` rule: empty means every build, else at least one module in the plan. */
export function showsFor(showFor: string[] | undefined, counts: Map<string, number>): boolean {
  if (!showFor || showFor.length === 0) return true;
  return showFor.some((id) => (counts.get(id) ?? 0) > 0);
}

/** What a repeat chapter calls one unit, e.g. "Pump" for "Pump 1, Pump 2". */
const UNIT_WORD: Record<string, string> = {
  "standard-pump": "Pump",
  "stepper-pump": "Stepper",
  "hive-mind": "HIVE MIND",
};

export function unitWord(cat: Catalogue, moduleId: string): string {
  return UNIT_WORD[moduleId] ?? cat.modules[moduleId]?.name ?? moduleId;
}

/**
 * The chapters this build needs, sorted by `order`, each with only the steps
 * this build needs. A repeat chapter whose module isn't in the plan is done
 * zero times, so it is left out.
 */
export function guideFor(cat: Catalogue, plan: Plan, files: GuideFile[]): GuideChapter[] {
  const counts = moduleCounts(plan);
  // A part the plan doesn't buy, such as a USB-C charger in a build with
  // battery backup, isn't needed, so the chapter doesn't list it.
  const bought = new Set(plan.buy.map((b) => b.id));
  const all = files.flatMap((f) => f.chapters);
  const out: GuideChapter[] = [];
  for (const ch of all) {
    if (!showsFor(ch.show_for, counts)) continue;
    const units = ch.repeat_for ? counts.get(ch.repeat_for) ?? 0 : 1;
    if (units < 1) continue;
    const steps = ch.steps.filter((s) => showsFor(s.show_for, counts));
    if (steps.length === 0) continue;
    const word = ch.repeat_for ? unitWord(cat, ch.repeat_for) : "";
    out.push({
      id: ch.id,
      order: ch.order,
      title: ch.title,
      status: ch.status,
      intro: ch.intro,
      time_minutes: ch.time_minutes,
      tools: ch.tools,
      repeatFor: ch.repeat_for,
      units,
      // One unit needs no number: a single HIVE MIND ticks "Done", like any other chapter.
      unitLabels: units > 1 ? Array.from({ length: units }, (_, i) => `${word} ${i + 1}`) : ["Done"],
      needs: ch.you_need.filter((n) => !n.part || bought.has(n.part)).map((n) => needLine(cat, n, units)),
      steps,
    });
  }
  // Array.prototype.sort is stable, so equal orders keep their file order.
  return out.sort((a, b) => a.order - b.order);
}

function needLine(cat: Catalogue, n: Need, units: number): NeedLine {
  if (n.part) {
    return { kind: "part", id: n.part, name: cat.parts[n.part]?.name ?? n.part, qty: n.qty * units };
  }
  const id = n.print ?? "";
  return { kind: "print", id, name: cat.prints[id]?.name ?? id, qty: n.qty * units };
}

/** A caption that only tells you to tap the picture: shown under it on screen, not when enlarged or printed. */
export function isTapHint(caption: string | undefined): boolean {
  return /^\s*tap (it |the picture |the diagram )?to enlarge( it)?\.?\s*$/i.test(caption ?? "");
}

/* ----------------------------------------------------------------- ticks */

/** Ticks are keyed by step id and unit (1-based); a chapter done once uses unit 1. */
export function tickKey(stepId: string, unit: number): string {
  return `${stepId}#${unit}`;
}

export type Ticks = Record<string, boolean>;

export interface Progress {
  done: number;
  total: number;
}

export function chapterProgress(ch: GuideChapter, ticks: Ticks): Progress {
  let done = 0;
  for (const s of ch.steps) {
    for (let u = 1; u <= ch.units; u++) if (ticks[tickKey(s.id, u)]) done++;
  }
  return { done, total: ch.steps.length * ch.units };
}

export function guideProgress(chapters: GuideChapter[], ticks: Ticks): Progress {
  return chapters.reduce(
    (acc, ch) => {
      const p = chapterProgress(ch, ticks);
      return { done: acc.done + p.done, total: acc.total + p.total };
    },
    { done: 0, total: 0 },
  );
}

/** The first step, in guide order, with a unit not ticked yet; null when all are done. */
export function nextStep(chapters: GuideChapter[], ticks: Ticks): { chapter: string; step: string; unit: number } | null {
  for (const ch of chapters) {
    for (const s of ch.steps) {
      for (let u = 1; u <= ch.units; u++) {
        if (!ticks[tickKey(s.id, u)]) return { chapter: ch.id, step: s.id, unit: u };
      }
    }
  }
  return null;
}

/* ------------------------------------------------------------------ text */

/*
 * The format allows **bold**, *italic*, [text](https://…), blank-line paragraphs
 * and "- " bullet lists. Nothing else: the page renders these spans as React
 * elements and never injects content as HTML.
 */

export type Span =
  | { t: "text"; v: string }
  | { t: "b"; v: string }
  | { t: "i"; v: string }
  | { t: "a"; v: string; href: string };

export type Block = { t: "p"; spans: Span[] } | { t: "ul"; items: Span[][] };

const INLINE = /\*\*([^*]+?)\*\*|\*([^*\s][^*]*?)\*|\[([^\]]+)\]\((https:\/\/[^\s)]+)\)/g;

export function parseInline(text: string): Span[] {
  const spans: Span[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) spans.push({ t: "text", v: text.slice(last, at) });
    if (m[1] !== undefined) spans.push({ t: "b", v: m[1] });
    else if (m[2] !== undefined) spans.push({ t: "i", v: m[2] });
    else spans.push({ t: "a", v: m[3], href: m[4] });
    last = at + m[0].length;
  }
  if (last < text.length) spans.push({ t: "text", v: text.slice(last) });
  return spans;
}

export function parseText(text: string): Block[] {
  const blocks: Block[] = [];
  for (const chunk of text.replace(/\r\n/g, "\n").split(/\n[ \t]*\n/)) {
    let para: string[] = [];
    let list: Span[][] = [];
    const flushPara = () => {
      if (para.length) blocks.push({ t: "p", spans: parseInline(para.join(" ")) });
      para = [];
    };
    const flushList = () => {
      if (list.length) blocks.push({ t: "ul", items: list });
      list = [];
    };
    for (const raw of chunk.split("\n")) {
      const line = raw.trim();
      if (!line) continue;
      if (line.startsWith("- ")) {
        flushPara();
        list.push(parseInline(line.slice(2).trim()));
      } else if (list.length && /^\s/.test(raw)) {
        // An indented line carries on the bullet above it.
        list[list.length - 1].push({ t: "text", v: " " }, ...parseInline(line));
      } else {
        flushList();
        para.push(line);
      }
    }
    flushPara();
    flushList();
  }
  return blocks;
}

/* ------------------------------------------------------------ validation */

const KEBAB = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const IMAGE = /^[a-z0-9]+(?:-[a-z0-9]+)*\.(webp|svg)$/;

/**
 * Check content files against the format. Returns a list of problems, empty
 * when the files are good. `imageExists` says whether a file is in img/.
 */
export function validateGuide(files: GuideFile[], cat: Catalogue, imageExists: (name: string) => boolean): string[] {
  const errors: string[] = [];
  const chapterIds = new Set<string>();
  const stepIds = new Set<string>();
  const isModule = (id: string) => id in cat.modules;
  const str = (v: unknown) => typeof v === "string" && v.trim().length > 0;

  files.forEach((f, fi) => {
    const where = `file ${fi + 1}`;
    if (f.schema !== 1) errors.push(`${where}: schema must be 1`);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(f.updated ?? "")) errors.push(`${where}: updated must be YYYY-MM-DD`);
    if (!Array.isArray(f.chapters)) {
      errors.push(`${where}: chapters must be a list`);
      return;
    }
    for (const ch of f.chapters) {
      const at = `chapter ${ch.id ?? "?"}`;
      if (!str(ch.id) || !KEBAB.test(ch.id)) errors.push(`${at}: id must be kebab-case`);
      else if (chapterIds.has(ch.id)) errors.push(`${at}: id is not unique`);
      chapterIds.add(ch.id);
      if (!Number.isInteger(ch.order)) errors.push(`${at}: order must be an integer`);
      if (!str(ch.title)) errors.push(`${at}: title is required`);
      if (!str(ch.intro)) errors.push(`${at}: intro is required`);
      if (ch.status !== "tested" && ch.status !== "in-test") errors.push(`${at}: status must be tested or in-test`);
      if (!Array.isArray(ch.show_for)) errors.push(`${at}: show_for must be a list`);
      else for (const m of ch.show_for) if (!isModule(m)) errors.push(`${at}: show_for has unknown module ${m}`);
      if (ch.repeat_for !== null && !(typeof ch.repeat_for === "string" && isModule(ch.repeat_for))) {
        errors.push(`${at}: repeat_for must be null or a catalogue module`);
      }
      if (!(ch.time_minutes === null || (Number.isInteger(ch.time_minutes) && ch.time_minutes > 0))) {
        errors.push(`${at}: time_minutes must be null or a positive integer`);
      }
      if (!Array.isArray(ch.tools) || !ch.tools.every(str)) errors.push(`${at}: tools must be a list of text`);
      if (!Array.isArray(ch.you_need)) errors.push(`${at}: you_need must be a list`);
      else {
        for (const n of ch.you_need) {
          const kinds = ["part", "print"].filter((k) => k in n);
          if (kinds.length !== 1) errors.push(`${at}: each you_need gives one of part or print`);
          if (n.part !== undefined && !(n.part in cat.parts)) errors.push(`${at}: unknown part ${n.part}`);
          if (n.print !== undefined && !(n.print in cat.prints)) errors.push(`${at}: unknown print ${n.print}`);
          if (!(Number.isInteger(n.qty) && n.qty > 0)) errors.push(`${at}: you_need qty must be a positive integer`);
        }
      }
      if (!Array.isArray(ch.steps) || ch.steps.length === 0) {
        errors.push(`${at}: needs at least one step`);
        continue;
      }
      for (const s of ch.steps) {
        const sat = `step ${s.id ?? "?"}`;
        if (!str(s.id) || !KEBAB.test(s.id)) errors.push(`${sat}: id must be kebab-case`);
        else if (stepIds.has(s.id)) errors.push(`${sat}: id is not unique`);
        stepIds.add(s.id);
        if (!str(s.title)) errors.push(`${sat}: title is required`);
        if (!str(s.text)) errors.push(`${sat}: text is required`);
        if (s.show_for !== undefined) {
          if (!Array.isArray(s.show_for)) errors.push(`${sat}: show_for must be a list`);
          else for (const m of s.show_for) if (!isModule(m)) errors.push(`${sat}: show_for has unknown module ${m}`);
        }
        for (const k of ["caption", "warning", "check"] as const) {
          if (s[k] !== undefined && !str(s[k])) errors.push(`${sat}: ${k} must be text`);
        }
        if (s.image !== undefined) {
          if (!IMAGE.test(s.image)) errors.push(`${sat}: image must be a kebab-case .webp or .svg name`);
          else if (!imageExists(s.image)) errors.push(`${sat}: image ${s.image} is not in img/`);
          if (!str(s.alt)) errors.push(`${sat}: alt is required with an image`);
        } else if (s.alt !== undefined || s.caption !== undefined) {
          errors.push(`${sat}: alt and caption need an image`);
        }
        for (const field of [s.text, s.warning, s.check, s.caption]) {
          if (field?.includes("`")) errors.push(`${sat}: backticks aren't in the format; use **bold**`);
          for (const bad of field?.match(/\]\((?!https:\/\/)[^)]*\)/g) ?? []) {
            errors.push(`${sat}: links must be https: ${bad}`);
          }
        }
      }
    }
  });
  return errors;
}
