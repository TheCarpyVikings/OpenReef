# OpenReef marketing site — "The Dive"

Scroll-driven 3D journey: the page dives from the water surface to the reef floor, with
each feature beat anchored to the scene. Plan of record + copy deck: `docs/website-plan.md`.

Standalone Vite + React + react-three-fiber app — deliberately separate from the root
Next.js dashboard so it never entangles with the app's auth/secrets work.

## Run

```bash
cd site
pnpm install
pnpm dev        # local dev
pnpm build      # type-check + production build to dist/
pnpm preview    # serve the production build
```

## Deploy

Create a separate Vercel project with **Root Directory = `site`** (framework: Vite).
No env vars needed.

## Feature screenshots

The feature cards expect fresh screenshots from the **current HA integration** (not the
old v1 app) in `public/demos/`. Cards hide their image until the file exists. Capture
them all in one go against your running Home Assistant:

```bash
HA_URL=http://homeassistant.local:8123 HA_TOKEN=<long-lived-token> pnpm capture
```

See `tools/capture-demos.mjs` for options (tab selection, viewport, Chrome path).
It logs into the frontend headlessly, clicks each panel tab through the shadow DOM,
and writes `mission-control.png`, `dosing.png`, `awc.png`, etc.

## The demo tank (`/demo/`)

`/demo/` mounts the real `openreef-panel.js` in the browser. Nothing behind it is a
Home Assistant. A made-up tank is played through the real backend once, and the answers
are recorded.

| File | What it does |
|---|---|
| `tools/demo_story.py` | The made-up tank and its last two months. Change this to change what a visitor sees. |
| `tools/demo_tank.py` | Runs the integration on the fake Home Assistant in `tests/`, with a clock the story can wind on. |
| `tools/demo-fixtures.py` | Plays the story, records every read, and pins the panel. Writes `public/demo/`. |
| `tools/demo-smoke.mjs` | The gate. Opens every tab, the Reef Report and Reef Pulse, on a desktop today and on a phone 45 days later. |
| `src/demo/shim.ts` | Stands in for Home Assistant in the browser. Plays the recorded answers back and handles the buttons. |
| `src/demo/calendar.ts` | Moves the recorded dates to the visitor's day. |

Refresh it after a panel change, then commit `public/demo/`:

```bash
pnpm demo:refresh                          # record, build, gate (about three minutes)
DEMO_DATE=2027-02-01 pnpm demo:refresh     # the same, as another day's refresh would
```

The monthly `demo-refresh` workflow does the same and opens a pull request.

**When the refresh stops**, its message names the command or the tab and the file to change.
These need nobody:

- A new read command, if the panel sends it, its name looks like a read, it needs no
  parameters, and running it leaves the tank as it was. It is recorded by itself.
- A new button. The demo says kindly that the button needs OpenReef running at home.

These need a person:

- A read with parameters. Add the questions to ask it to `ASK` in `tools/demo-fixtures.py`.
- A button that should work on the made-up tank. Give it an answer in `src/demo/shim.ts`.
- A step of the story the backend now refuses, or a tab with nothing on it. Change
  `tools/demo_story.py`.
- A tab that opens without the made-up tank on it. The gate looks for its names and numbers,
  listed under `FACTS` in `tools/demo-smoke.mjs`. Fix the answer, or change the fact if the
  panel now says it another way.

Never edit `public/demo/` by hand, and never let a button claim something the demo didn't do.

## Mobile audits

Two separate tools, easy to confuse:

- **`tools/mobile-audit.mjs`** — audits **this site**. Loads it at iPhone SE/15/15 Pro
  Max, Pixel 8 and iPad mini metrics and reports horizontal overflow, tiny tap targets,
  how much screen the buddy bubble eats, and per-section screenshots.
  `node tools/mobile-audit.mjs [url]`

- **`tools/panel-mobile-audit.mjs`** — audits **the HA panel**. `/demo/` mounts the real
  `openreef-panel.js` against fixtures, which makes it a full-panel layout lab. This
  sweeps every tab at iPhone 15 Pro Max, iPhone 14/15, iPad Pro 12.9 and desktop, and
  reports what a screenshot cannot: elements overflowing the viewport, text clipped by a
  too-narrow grid column, sub-32px tap targets, and how much vertical space the nav eats
  before the first card appears.

```bash
python3 tools/demo-fixtures.py   # pin the CURRENT panel into public/demo/
pnpm build
pnpm panel:mobile-audit -- --shots /tmp/shots
```

Exit code 1 means something overflows horizontally — a real bug. Tap targets and page
heights are printed for judgement, not gated. This is how the 0.7.33 panel mobile pass
was measured: the nav was 787px tall on a 932px screen, first card 1,129px down.

## Before launch

- [ ] Wire `FORM_ENDPOINT` in `src/ui/Sections.tsx` to Buttondown/Formspree/Tally
      (until then the form falls back to a mailto).
- [x] Feature screenshots captured from the live HA integration (`pnpm capture`).
- [x] Comparison prices verified against UK retailers, July 2026.
- [ ] Deploy to OpenReef.co.uk and re-check the OG card renders on socials.
- [ ] Mobile QA pass (only verified at 1440×900 so far).

## How it hangs together

- `src/reef.ts` — shared mutable state bridging DOM (writes) and the R3F frame loop
  (reads): scroll progress, sun hour, health score, spawn pulse. Also camera depth
  keyframes and channel curves.
- `src/scene/Scene.tsx` — the whole 3D scene (water shader, god rays, fish schools,
  procedural reef, health ring, light rail, spawn burst, dosing pumps, Apex throne).
- `src/copy.ts` — features, tiers, comparison rows, price-ticker items.
- `src/ui/Sections.tsx` — all DOM sections and interactive widgets.
- Reduced-motion / no-WebGL visitors get a static gradient background; every section
  is plain crawlable HTML either way.
