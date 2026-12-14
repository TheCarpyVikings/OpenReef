# Build guide content format, version 1

Two threads share this format:
- **The pack thread** (private CAD repo) writes the hardware chapters and their pictures.
- **The page thread** (OpenReef site) writes the software chapters and renders both.

Follow it exactly. Neither thread changes it; ask the desk if it doesn't fit.

## Files
- **`guide.json`:** one JSON object, UTF-8.
- **`img/`,** next to `guide.json`:
  - pictures as `.webp`, at most 1600 px wide and 300 KB each;
  - diagrams as `.svg`.
  - File names are lowercase kebab-case, and every file name is unique.

## Top level
```json
{ "schema": 1, "updated": "YYYY-MM-DD", "chapters": [ Chapter, ... ] }
```

## Chapter
| Field | Type | Meaning |
|---|---|---|
| `id` | string, kebab-case, unique | Stable: ticks are keyed on it. |
| `order` | integer | The page sorts chapters by this. The hardware pack uses 10–95; the software chapters use 100–150. |
| `title` | string | Short, e.g. "Build the HIVE MIND". |
| `show_for` | string[] | Catalogue module ids. The chapter shows when the plan has at least one of them. `[]` means every build. |
| `repeat_for` | string or null | A catalogue module id. The builder does the chapter once per unit of that module, e.g. `"standard-pump"`. |
| `status` | `"tested"` or `"in-test"` | `in-test`: the page says this part of the design is still being tested. |
| `intro` | string | 1–3 sentences. |
| `time_minutes` | integer or null | A rough time for one unit. |
| `tools` | string[] | Tools needed. Can be empty. |
| `you_need` | Need[] | Per unit: `{"part": "<catalogue part id>", "qty": n}` or `{"print": "<catalogue print id>", "qty": n}`. Can be empty. |
| `steps` | Step[] | In order; at least one. |

## Step
| Field | Type | Meaning |
|---|---|---|
| `id` | string, unique across the whole file and both files | E.g. `"hive-mind-04"`. |
| `title` | string | A short instruction, e.g. "Bolt the cup to the wall". |
| `text` | string | Plain sentences. Formatting allowed: `**bold**`, `*italic*` and `[text](https://…)` only. A blank line starts a new paragraph; lines starting `- ` make a bullet list. |
| `show_for` | string[], optional | The step shows only when the plan has one of these modules, e.g. a pH step inside the sensors chapter. |
| `image` | string, optional | A file name in `img/`. |
| `alt` | string, required when `image` is set | What the picture shows, for screen readers. |
| `caption` | string, optional | One line under the picture. |
| `warning` | string, optional | Safety, or a step that is hard to undo. Shown in a red box. |
| `check` | string, optional | How to tell the step is right. Shown with a tick. |

## Ids
- Module, part and print ids come from `catalogue/catalogue.json` on OpenReef main.
- The page thread adds the module `hub-cup` and the prints `hub-tub`, `hub-face` and `hub-insert-m1s`.
- Use no other ids.

## Public
- Everything in these files is published.
- No people's names, local paths, hostnames, internal test numbers or tool names.
