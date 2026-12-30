# Small screens

A key lets a small screen look at your tank, tick off jobs and save test results.
A small screen can be a round watch, an e-ink frame or an old tablet. The key
can't switch anything or change a setting. It is OpenReef's own key, so the
screen needs no Home Assistant login.

## Make a key

You need to be a Home Assistant administrator.

1. In OpenReef, open **Settings**, then **Small screens** under **Safety & system**.
2. Type a name for the screen. The name appears in the activity list each time
   the screen saves something.
3. Tap **Make a key**.
4. Tap **Copy key** and put the key in the screen's own settings.
5. Tap **Done**. OpenReef keeps only a fingerprint of the key and can't show the
   key again.

You can have 8 screens. Give each one its own key, so that you can remove one
without touching the others.

## Remove a key

In the same card, tap **Remove** beside the screen. The key stops working at
once. What the screen saved stays in your records.

If you delete the OpenReef integration, all the keys are deleted with it.

## If a screen is lost

Remove its key. Until you do, whoever has the screen can do what the screen
could do.

| They could | They couldn't |
|---|---|
| Read your readings, alerts, jobs, test results and mode | Switch a pump, plug, heater or light |
| Log a job or a test result that isn't true, up to 30 saves an hour | Change a mode, dose, schedule or setting |
| Take back a job that the same screen logged in the last 10 minutes | Log in to Home Assistant, or see your cameras, notes or devices |

A false test result can still mislead you, and the dosing advice on the page
is worked out from your results. A false water change also lowers the litres that
OpenReef counts in your mixing vessel. After you lose a screen, look for its name
in the activity list, delete what you didn't log, and check the vessel's level.

**Over plain `http`, anyone on the same network can read the key as it goes
past.** They could then do what the first column says, and nothing in the
second. Use `https` if your Home Assistant has it. Don't use a key over plain
`http` on a network you share with people you don't trust, or across the internet.

## What a key can and can't tick off

The key logs a job in your records. It never does the job. Some jobs are refused
because logging them goes further:

- **Hatchery, culture, food shelf, hand feeding and dosing line jobs.** Each has its own
  button in OpenReef, which also moves a clock, a bottle or a pump's record.
- **A water change that uses up the mixed saltwater.** Closing the batch ends its
  stirring schedule, so the mixing pump would stop. The same goes for one that takes
  the vessel below your lowest level for the pumps while they are stirring.
- **A water amount taken from mixed saltwater that your automatic water changes
  depend on.** This applies when the mixing station is set to block changes, or when
  changes draw straight from the vessel. Fewer litres could stop a change, or let
  one use up the batch. You can still log the job without an amount.

Each time a screen logs a job, OpenReef sends the Home Assistant event
`openreef_maintenance_done` with `source: screen`, as it does for the panel. An
automation of your own that listens for that event will run. If yours switches
something and you don't want a screen to set it off, add a condition on `source`.

## For someone writing a screen

There are four requests, all under one address:

```
http://homeassistant.example:8123/api/openreef/screen/v1/
```

- Send the key in the header `X-OpenReef-Key`.
- Send and expect JSON. A body can be up to 4096 bytes.
- Times in answers are UTC, like `2026-06-01T18:30:00+00:00`.
- A web page from another address can't use the key, because OpenReef sends no
  CORS permission for this header.

The key in these examples is made up.

### Look

```bash
curl -H "X-OpenReef-Key: openreef_made-up-example-key" \
  http://homeassistant.example:8123/api/openreef/screen/v1/look
```

Looking changes nothing, however often you ask. Every 15 seconds is fine.

```json
{
  "shape": 1,
  "openreef": "0.7.251",
  "now": "2026-06-01T18:30:00+00:00",
  "health": {"score": 84, "status": "warning", "topReason": "Water change due", "workedOutAt": "2026-06-01T18:29:40+00:00"},
  "mode": {"name": "Feed", "startedAt": "2026-06-01T18:25:00+00:00", "endsAt": "2026-06-01T18:40:00+00:00"},
  "alerts": [{"title": "Tank temperature near threshold", "severity": "warning", "since": "2026-06-01T17:02:11+00:00"}],
  "readings": [{"id": "temp", "name": "Tank temperature", "value": 26.8, "unit": "°C", "status": "warning", "inRange": true, "ageSeconds": 42, "stale": false}],
  "jobs": [{"id": "water_change", "name": "Water change", "state": "due", "lastDone": "2026-05-24T09:10:00+00:00", "nextDue": null, "canTick": true, "takesWater": true}],
  "tests": [{"id": "alkalinity", "name": "Alkalinity", "unit": "dKH", "last": {"value": 8.2, "unit": "dKH", "at": "2026-05-30T19:00:00+00:00"}}]
}
```

| Field | Meaning |
|---|---|
| `shape` | The version of this answer's layout. New fields can appear without a new number |
| `now` | When OpenReef answered. Use it to work out ages if the screen has no clock |
| `health.score` | 0 to 100, or `null` while OpenReef can't grade the tank |
| `health.status` | `ok`, `warning`, `critical`, `unknown`, `starting` or `error` |
| `health.topReason` | Reef Health's own sentence. It can name a piece of equipment |
| `mode.endsAt` | When the mode goes back by itself, or `null` if it doesn't |
| `alerts[].severity` | `critical` or `warning`. Critical ones come first |
| `alerts[].since` | When OpenReef noted the alert, or `null` if it hasn't yet |
| `readings[].value` | Rounded as the panel rounds it. A leak or level sensor gives a word. `null` means the sensor isn't reporting |
| `readings[].status` | The panel's colour: `ok`, `warning` (near a limit), `critical`, `unknown` or `muted` |
| `readings[].inRange` | `true`, `false`, or `null` when nobody can say. A muted reading still says |
| `readings[].stale` | `true` when the sensor has said nothing for longer than your probe health setting |
| `jobs[].state` | `ok`, `due` or `overdue` |
| `jobs[].nextDue` | `null` when the job is already due |
| `jobs[].canTick` | `false` for the jobs that are refused by kind |
| `jobs[].takesWater` | Whether you can send a water amount |
| `tests[].last` | The newest result, or `null`. Salinity logged as SG is shown as SG |

### Job done

```bash
curl -X POST -H "X-OpenReef-Key: openreef_made-up-example-key" \
  -d '{"request": "a1b2c3d4-0001", "job": "water_change", "water": 20, "waterUnit": "L"}' \
  http://homeassistant.example:8123/api/openreef/screen/v1/job
```

| Field | Meaning |
|---|---|
| `request` | An id you make up for this tap, 8 to 64 letters, digits, `-` or `_` |
| `job` | An `id` from the look answer |
| `at` | Optional. When it was done, like `2026-06-01T19:30`. With no time zone it is Home Assistant's own. Up to 7 days ago |
| `water`, `waterUnit` | Optional, for a job with `takesWater`. The unit is `L` or `%` |

```json
{"entry": "screen:0f1e2d3c4b5a:a1b2c3d4-0001", "job": "water_change", "name": "Water change", "at": "2026-06-01T18:30:00+00:00", "litresFromBatch": 20, "repeat": false}
```

**If you don't hear an answer, send the same request again with the same
`request` id.** OpenReef saves it once. The second answer describes what was saved
the first time, with `"repeat": true`. Use a new id for each new tap.

### Take a job back

```bash
curl -X POST -H "X-OpenReef-Key: openreef_made-up-example-key" \
  -d '{"entry": "screen:0f1e2d3c4b5a:a1b2c3d4-0001"}' \
  http://homeassistant.example:8123/api/openreef/screen/v1/take-back
```

```json
{"entry": "screen:0f1e2d3c4b5a:a1b2c3d4-0001", "takenBack": true, "litresReturned": 20, "repeat": false, "message": "Water change taken back, 20 L put back in the mix vessel."}
```

`entry` comes from the job's answer. It also serves as this request's id, so
asking twice is safe. A screen can take back only a job it logged itself, for
10 minutes after it logged it. That is long enough to notice a wrong tap. It is
too short for a lost screen to undo yesterday's work.

### Test result

```bash
curl -X POST -H "X-OpenReef-Key: openreef_made-up-example-key" \
  -d '{"request": "a1b2c3d4-0002", "test": "alkalinity", "value": 8.2, "unit": "dKH", "kit": "Salifert"}' \
  http://homeassistant.example:8123/api/openreef/screen/v1/test
```

| Field | Meaning |
|---|---|
| `request`, `at` | As for a job |
| `test` | `alkalinity`, `calcium`, `magnesium`, `nitrate`, `phosphate`, `salinity`, `ph` or `temp` |
| `value` | The number |
| `unit` | The `unit` from the look answer. Salinity can also be `SG`. Leave it out for a test with no unit |
| `kit` | Optional. The test kit's name, up to 40 letters |

```json
{"entry": "screen:0f1e2d3c4b5a:a1b2c3d4-0002", "test": "alkalinity", "name": "Alkalinity", "value": 8.2, "unit": "dKH", "at": "2026-06-01T18:30:00+00:00", "kit": "Salifert", "repeat": false}
```

### When OpenReef says no

A refusal has a status, a code and one sentence to show:

```json
{"error": "too_late", "message": "It's too late to take that back here, so do it in OpenReef."}
```

| Status | `error` | Why |
|---|---|---|
| 400 | `not_json` | The body isn't a JSON object |
| 401 | `key_not_accepted` | The key is missing, wrong or removed. The answer comes after a second |
| 403 | `not_yours` | This screen didn't log that entry |
| 404 | `unknown_request` | There is no such request |
| 404 | `no_such_job` | That entry isn't a logged job |
| 405 | `wrong_method` | Look is a `GET`, the others are `POST` |
| 408, 413 | `too_slow`, `too_big` | The body took over 10 seconds, or is over 4096 bytes |
| 409 | `request_id_used` | That `request` id was used for something else |
| 409 | `taken_back` | That job was logged and then taken back |
| 409 | `deleted` | That was saved, and then deleted in OpenReef |
| 409 | `too_late` | The job was logged more than 10 minutes ago |
| 409 | `empties_batch`, `stops_the_stir`, `guards_water_changes` | The water could stop a pump or a water change. See above |
| 409 | `history_full` | OpenReef already has 250 newer results for this test |
| 422 | `unknown_job`, `unknown_test` | OpenReef doesn't track that job, or has no such test |
| 422 | `not_from_here` | The job has its own button in OpenReef |
| 422 | `no_water`, `bad_amount`, `bad_unit` | The water amount, or a unit, isn't one OpenReef takes here |
| 422 | `not_a_number`, `bad_value` | The number isn't a number, or is outside what the test can give |
| 422 | `bad_time`, `in_the_future`, `too_long_ago` | The time can't be read, is ahead, or is over 7 days old |
| 422 | `bad_request_id`, `bad_text`, `unknown_field` | A field is missing, too long or not one of those listed |
| 429 | `too_many_saves` | This screen has saved 30 times in the last hour. Repeats don't count |
| 500 | `failed` | Something went wrong. The Home Assistant log says what |
| 503 | `not_ready` | OpenReef is starting, or isn't loaded |

While Home Assistant itself stops or starts, the screen can also get no answer, a
503 with no body, or a 404. Show the last look and its age, and try again later.

A wrong key never counts as a failed Home Assistant login. An old screen left
on with a removed key therefore can't fill your notifications or get your address banned.
OpenReef writes at most one line an hour about it in the log.
