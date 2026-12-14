import { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { GITHUB_URL } from "../copy";
import catalogueJson from "../../../catalogue/catalogue.json";
import hardwareJson from "../guide/guide.hardware.json";
import softwareJson from "../guide/guide.software.json";
import type { Catalogue } from "../planner/catalogue.ts";
import { answersFromQuery, answersToQuery, buildPlan, REFERENCE_ANSWERS } from "../planner/plan.ts";
import type { Plan } from "../planner/plan.ts";
import {
  chapterProgress,
  guideFor,
  guideProgress,
  nextStep,
  isTapHint,
  parseText,
  tickKey,
} from "../guide/guide.ts";
import type { GuideChapter, GuideFile, Span, Step, Ticks } from "../guide/guide.ts";
import "../styles.css";
import "./deepdive.css";
import "./planner.css";
import "./guide.css";

/*
 * /guide/ — the build guide. The plan comes from the planner's URL query (same
 * keys, same parser); the steps from guide.hardware.json and guide.software.json
 * (format: src/guide/FORMAT.md); ticks live in localStorage.
 */

const cat = catalogueJson as unknown as Catalogue;
const FILES = [hardwareJson, softwareJson] as unknown as GuideFile[];
const IMG = "/guide/img/";

/* ------------------------------------------------------------------ storage */

const STORE_KEY = "openreef-guide-v1";

function loadTicks(): Ticks {
  try {
    const raw = JSON.parse(localStorage.getItem(STORE_KEY) ?? "null");
    if (raw && typeof raw === "object" && raw.ticks && typeof raw.ticks === "object") {
      const out: Ticks = {};
      for (const [k, v] of Object.entries(raw.ticks)) if (v === true) out[k] = true;
      return out;
    }
  } catch {
    /* private window or bad JSON: start empty */
  }
  return {};
}

function saveTicks(ticks: Ticks) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify({ ticks }));
  } catch {
    /* storage blocked: ticks last for this visit only */
  }
}

/* --------------------------------------------------------------- the build */

/** How "Your build" names each module: [one, many]. */
const BUILD_WORDS: Record<string, [string, string]> = {
  "hive-mind": ["HIVE MIND", "HIVE MINDs"],
  "standard-pump": ["standard pump", "standard pumps"],
  "stepper-pump": ["stepper pump", "stepper pumps"],
  "sensor-node": ["sensor node", "sensor nodes"],
  temperature: ["temperature probe", "temperature probes"],
  "sensor-board": ["sensor board", "sensor boards"],
  ph: ["pH probe", "pH probes"],
  orp: ["ORP probe", "ORP probes"],
  salinity: ["salinity probe", "salinity probes"],
  co2: ["CO₂ sensor", "CO₂ sensors"],
  "battery-backup": ["battery backup", "battery backups"],
  "hub-cup": ["hub cup", "hub cups"],
};

function buildLine(plan: Plan): string {
  return plan.modules
    .filter((m) => m.role !== "always")
    .map((m) => {
      const [one, many] = BUILD_WORDS[m.id] ?? [m.name.toLowerCase(), m.name.toLowerCase()];
      return `${m.count} ${m.count === 1 ? one : many}`;
    })
    .join(", ");
}

function timeText(ch: GuideChapter): string | null {
  if (ch.time_minutes === null) return null;
  const t = ch.time_minutes;
  const nice = t < 60 ? `${t} min` : t % 60 === 0 ? `${t / 60} h` : `${Math.floor(t / 60)} h ${t % 60} min`;
  return ch.units > 1 ? `About ${nice} each` : `About ${nice}`;
}

/* --------------------------------------------------------------------- text */

function Spans({ spans }: { spans: Span[] }) {
  return (
    <>
      {spans.map((s, i) => {
        if (s.t === "b") return <strong key={i}>{s.v}</strong>;
        if (s.t === "i") return <em key={i}>{s.v}</em>;
        if (s.t === "a")
          return (
            <a key={i} href={s.href} target="_blank" rel="noopener noreferrer">
              {s.v}
            </a>
          );
        return <span key={i}>{s.v}</span>;
      })}
    </>
  );
}

function Text({ text }: { text: string }) {
  return (
    <>
      {parseText(text).map((b, i) =>
        b.t === "p" ? (
          <p key={i}>
            <Spans spans={b.spans} />
          </p>
        ) : (
          <ul key={i}>
            {b.items.map((it, j) => (
              <li key={j}>
                <Spans spans={it} />
              </li>
            ))}
          </ul>
        ),
      )}
    </>
  );
}

/** One line of text with the inline formatting, no paragraphs. */
function Inline({ text }: { text: string }) {
  return <Spans spans={parseText(text).flatMap((b) => (b.t === "p" ? b.spans : b.items.flat()))} />;
}

/* ------------------------------------------------------------------- icons */

function TickIcon() {
  return (
    <svg className="gd-icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
      <path d="M4 12.5l5 5L20 6.5" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function WarnIcon() {
  return (
    <svg className="gd-icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
      <path d="M12 3L2 21h20L12 3z" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" />
      <path d="M12 10v5" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
      <circle cx="12" cy="18" r="1.3" fill="currentColor" />
    </svg>
  );
}

/* ------------------------------------------------------------------- parts */

function Picture({ step, onZoom }: { step: Step; onZoom: (s: Step) => void }) {
  if (!step.image) return null;
  const size = __GUIDE_IMAGE_SIZES__[step.image];
  return (
    <figure className="gd-figure">
      <button type="button" className="gd-zoom" onClick={() => onZoom(step)} aria-label={`Enlarge picture: ${step.alt ?? ""}`}>
        <img
          className="gd-img"
          src={IMG + step.image}
          alt={step.alt ?? ""}
          loading="lazy"
          decoding="async"
          width={size?.[0]}
          height={size?.[1]}
        />
      </button>
      {step.caption && (
        <figcaption className={isTapHint(step.caption) ? "gd-tap-hint" : undefined}>
          <Inline text={step.caption} />
        </figcaption>
      )}
    </figure>
  );
}

function StepCard({
  ch,
  step,
  n,
  ticks,
  toggle,
  onZoom,
}: {
  ch: GuideChapter;
  step: Step;
  n: number;
  ticks: Ticks;
  toggle: (key: string) => void;
  onZoom: (s: Step) => void;
}) {
  const all = ch.unitLabels.every((_, i) => ticks[tickKey(step.id, i + 1)]);
  return (
    <li className={`gd-step${all ? " done" : ""}`} id={`step-${step.id}`}>
      <h3>
        <span className="gd-step-n">{n}</span>
        <span>{step.title}</span>
      </h3>
      <div className="gd-text">
        <Text text={step.text} />
      </div>
      <Picture step={step} onZoom={onZoom} />
      {step.warning && (
        <div className="gd-warning" role="note">
          <WarnIcon />
          <div>
            <strong>Take care: </strong>
            <Inline text={step.warning} />
          </div>
        </div>
      )}
      {step.check && (
        <p className="gd-check">
          <TickIcon />
          <span>
            <strong>Check: </strong>
            <Inline text={step.check} />
          </span>
        </p>
      )}
      <div className={`gd-ticks${ch.units > 1 ? " gd-ticks-many" : ""}`}>
        {ch.unitLabels.map((label, i) => {
          const key = tickKey(step.id, i + 1);
          const on = !!ticks[key];
          return (
            <button
              key={key}
              type="button"
              className={`gd-tick${on ? " on" : ""}`}
              aria-pressed={on}
              aria-label={`${step.title}: ${label}`}
              onClick={() => toggle(key)}
            >
              <span className="gd-box" aria-hidden="true">
                {on && <TickIcon />}
              </span>
              {label}
            </button>
          );
        })}
      </div>
    </li>
  );
}

function ChapterSection({
  ch,
  ticks,
  toggle,
  onZoom,
}: {
  ch: GuideChapter;
  ticks: Ticks;
  toggle: (key: string) => void;
  onZoom: (s: Step) => void;
}) {
  const p = chapterProgress(ch, ticks);
  const time = timeText(ch);
  return (
    <section className="gd-chapter" id={`ch-${ch.id}`} aria-labelledby={`ch-${ch.id}-title`}>
      <h2 id={`ch-${ch.id}-title`}>{ch.title}</h2>
      {ch.status === "in-test" && (
        <p className="gd-intest">
          <strong>Still being tested.</strong> This part of the design is in test, so details may change.
        </p>
      )}
      <div className="gd-intro">
        <Text text={ch.intro} />
      </div>
      {ch.units > 1 && (
        <p className="gd-repeat">
          Do this {ch.units} times: {ch.unitLabels.join(", ")}. Each step has a tick for each one.
        </p>
      )}
      <dl className="gd-meta">
        {time && (
          <div>
            <dt>Time</dt>
            <dd>{time}</dd>
          </div>
        )}
        {ch.tools.length > 0 && (
          <div>
            <dt>Tools</dt>
            <dd>{ch.tools.join(" · ")}</dd>
          </div>
        )}
        <div>
          <dt>Progress</dt>
          <dd>
            {p.done} of {p.total} {p.total === 1 ? "tick" : "ticks"}
          </dd>
        </div>
      </dl>
      {ch.needs.length > 0 && (
        <div className="gd-need">
          <h3>You need</h3>
          <ul>
            {ch.needs.map((n) => (
              <li key={`${n.kind}:${n.id}`}>
                <span className="gd-need-n">{n.qty} ×</span> {n.name}
                {n.kind === "print" && <small> (printed)</small>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <ol className="gd-steps">
        {ch.steps.map((s, i) => (
          <StepCard key={s.id} ch={ch} step={s} n={i + 1} ticks={ticks} toggle={toggle} onZoom={onZoom} />
        ))}
      </ol>
    </section>
  );
}

function Contents({ chapters, ticks }: { chapters: GuideChapter[]; ticks: Ticks }) {
  const all = guideProgress(chapters, ticks);
  const next = nextStep(chapters, ticks);
  return (
    <nav className="pl-card gd-contents" aria-label="Contents">
      <div className="gd-contents-head">
        <h2>Contents</h2>
        <span className="gd-progress">
          {all.done} of {all.total} {all.total === 1 ? "tick" : "ticks"}
        </span>
      </div>
      <div className="gd-bar" aria-hidden="true">
        <span style={{ width: `${all.total ? (100 * all.done) / all.total : 0}%` }} />
      </div>
      {chapters.some((ch) => ch.units > 1) && (
        <p className="gd-tick-note">Chapters you build more than once have a tick for each one.</p>
      )}
      {next ? (
        <a className="btn btn-primary gd-continue" href={`#step-${next.step}`}>
          {all.done === 0 ? "Start at the first step →" : "Continue where you left off →"}
        </a>
      ) : (
        <p className="gd-alldone">
          <TickIcon /> Every step is ticked. Enjoy the tank.
        </p>
      )}
      <ol className="gd-toc">
        {chapters.map((ch) => {
          const p = chapterProgress(ch, ticks);
          return (
            <li key={ch.id} className={p.done === p.total ? "done" : ""}>
              <a href={`#ch-${ch.id}`}>{ch.title}</a>
              {ch.units > 1 && <span className="gd-times"> ×{ch.units}</span>}
              <span className="gd-toc-p">
                {p.done} of {p.total}
              </span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

/* ------------------------------------------------------------------- page */

function Guide() {
  const fromQuery = useMemo(() => answersFromQuery(window.location.search), []);
  const answers = fromQuery ?? REFERENCE_ANSWERS;
  const query = answersToQuery(answers);
  const plan = useMemo(() => buildPlan(cat, answers), [answers]);
  const chapters = useMemo(() => guideFor(cat, plan, FILES), [plan]);
  const [ticks, setTicks] = useState<Ticks>(loadTicks);
  const [zoom, setZoom] = useState<Step | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => saveTicks(ticks), [ticks]);

  // The page renders after load, so the browser can't jump to a #step link itself.
  useEffect(() => {
    const id = decodeURIComponent(window.location.hash.slice(1));
    if (id) document.getElementById(id)?.scrollIntoView();
  }, []);

  useEffect(() => {
    const d = dialog.current;
    if (!d) return;
    if (zoom && !d.open) d.showModal();
    if (!zoom && d.open) d.close();
  }, [zoom]);

  // Lazy pictures may not have loaded when someone prints: load them all first.
  useEffect(() => {
    const eager = () => document.querySelectorAll<HTMLImageElement>("img.gd-img").forEach((img) => (img.loading = "eager"));
    window.addEventListener("beforeprint", eager);
    return () => window.removeEventListener("beforeprint", eager);
  }, []);

  const toggle = (key: string) =>
    setTicks((t) => {
      const next = { ...t };
      if (next[key]) delete next[key];
      else next[key] = true;
      return next;
    });

  return (
    <>
      <div className="static-bg" />
      <nav className="topnav pl-nav">
        <a className="topnav-brand" href="/">
          <img src="/logo.png" alt="" /> OpenReef
        </a>
        <div className="topnav-links">
          <a className="dd-back" href="/">
            ← The dive
          </a>
          <a href="/features/">Deep dives</a>
          <a className="topnav-build" href={`/planner/?${query}`}>
            Build your own
          </a>
          <a className="pl-nav-gh" href={GITHUB_URL}>
            GitHub
          </a>
        </div>
      </nav>
      <main className="dd pl gd">
        <article>
          <h1>Build guide</h1>
          <p className="dd-lede">
            Step by step, for exactly the build your plan gave you. Tick each step as you go; your ticks stay in this browser.
          </p>

          <section className="pl-card gd-build" aria-label="Your build">
            <p>
              <strong>Your build:</strong> {buildLine(plan)}.
            </p>
            {fromQuery ? (
              <a className="gd-change" href={`/planner/?${query}`}>
                Change your build →
              </a>
            ) : (
              <p className="gd-example">
                This is the planner's example build, because no plan came with the link.{" "}
                <a href={`/planner/?${query}`}>Make your own plan →</a>
              </p>
            )}
          </section>

          <Contents chapters={chapters} ticks={ticks} />

          {chapters.map((ch) => (
            <ChapterSection key={ch.id} ch={ch} ticks={ticks} toggle={toggle} onZoom={setZoom} />
          ))}

          <p className="gd-print-row">
            <button type="button" className="btn btn-ghost" onClick={() => window.print()}>
              Print this guide
            </button>
          </p>

          <footer className="dd-footer">
            <p>
              Built in the open by one reefer and a soldering iron. © 2026 OpenReef · <a href="/planner/">Build planner</a> ·{" "}
              <a href="/features/">Deep dives</a>
            </p>
          </footer>
        </article>
      </main>

      <dialog ref={dialog} className={`gd-dialog${zoom?.image?.endsWith(".svg") ? " gd-dialog-diagram" : ""}`} onClose={() => setZoom(null)} onClick={(e) => e.target === e.currentTarget && setZoom(null)}>
        {zoom?.image && (
          <figure>
            {zoom.image.endsWith(".svg") && <p className="gd-pan-hint">Scroll to see the whole diagram.</p>}
            <div className="gd-pan">
              <img src={IMG + zoom.image} alt={zoom.alt ?? ""} width={__GUIDE_IMAGE_SIZES__[zoom.image]?.[0]} height={__GUIDE_IMAGE_SIZES__[zoom.image]?.[1]} />
            </div>
            {zoom.caption && !isTapHint(zoom.caption) && (
              <figcaption>
                <Inline text={zoom.caption} />
              </figcaption>
            )}
          </figure>
        )}
        <button type="button" className="btn btn-ghost gd-close" onClick={() => setZoom(null)}>
          Close
        </button>
      </dialog>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Guide />);
