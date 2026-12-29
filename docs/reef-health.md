# Reef Health in Home Assistant

OpenReef works Reef Health out itself, whether or not the panel is open, and
offers it as a normal sensor: `sensor.openreef_reef_health`. Use it on any
dashboard, in any automation, or on another screen. It only reads. It never
moves equipment.

The number is the one in the panel's ring. The weekly Reef Report has a score of
its own, which is a different thing.

## What it says

The state is the score from 0 to 100.

| Attribute | Meaning |
|---|---|
| `grade` | A to E |
| `status` | `ok`, `warning`, `critical`, `unknown`, `starting` or `error` |
| `top_reason` | The first thing to know |
| `next_action` | What to do about it |
| `cap` | The ceiling in force, such as 35 while a leak detector is wet |
| `categories` | Points out of 100 for `life`, `stability`, `chemistry`, `equipment`, `maintenance` and `confidence` |
| `trends_learning` | How many trends still need more history |
| `worked_out_at` | When this answer was worked out |

## When there is no score

- **OpenReef can't see the tank.** The state is `unknown`, and `top_reason` says
  why. The panel shows 50 with no grade for the same tank.
- **Home Assistant is starting.** The state is `unknown` and `status` is
  `starting` until every mapped sensor and armed switch has reported, for five
  minutes at most. After that, whatever is still missing counts as missing.

In an automation, trigger on a number and check for `unknown` first:

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.openreef_reef_health
    below: 70
    for: "00:05:00"
```

`numeric_state` ignores `unknown`, so a restart does not set this off.

## How often

A change counts within a minute, and never more than once a minute. Trends are
read from the recorder at most once an hour, two sensors at a time. A sensor
without long-term statistics needs a week of raw rows, so it is read every six
hours.

The same answer is written again every ten minutes at most, so
`worked_out_at` can be that old on a steady tank.

## The day's row in the Reef Report

The integration writes one Reef Health row for each local day and refreshes it
every six hours. A day it couldn't see the tank stays a gap.

## Working on it

`health.py` is the maths and has no Home Assistant imports. The panel keeps its
own copy in JavaScript. `tests/test_health.py` runs both over the same tanks, so
change both or neither. `health_monitor.py` decides when, and
`tests/ha_runtime/reef_health_checks.py` runs it in a real Home Assistant with a
real recorder and prints what it costs.
