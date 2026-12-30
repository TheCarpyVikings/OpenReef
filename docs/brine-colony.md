# Old brine and the brine shrimp colony

Added in OpenReef 0.7.250. Two things changed for baby brine shrimp:

- A batch past its time is no longer only discarded. OpenReef asks where it
  went.
- Live Cultures has a new species, the **Brine shrimp colony**, for growing
  brine shrimp on to adults.

Nothing here runs a pump or switches equipment. Every step logs something you
did by hand.

## Where did it go?

The Brine hatchery page shows **Where did it go?** on the container and on the
fridge bottle. It replaces **Discard old brine** and **Empty**. Tap it, then say
how much went where:

| Choice | What it logs |
|---|---|
| **Fed to the tank** | A hand feed of that many ml. It appears in today's feeds and in the feeding totals. A feed from a batch past its time is marked *past its best*. |
| **Grown on** | That many ml into the colony. Offered only when a colony vessel exists. |
| **Thrown away** | The same as the old Discard. |

One batch can be split between all three in one go.

- **A batch past its time** must be placed in full. What you do not enter is
  counted as thrown away, so the amounts always add up to what was there. The
  vessel is then empty and ready for fresh brine.
- **A batch still inside its time** can be moved in part. What you leave keeps
  the clock it already had.
- **Fed it all** and **Threw it all away** fill the form in one tap.
- **A trace** under 0.1 ml, which a timed pump can leave behind, is too small
  to type. Once it is past its time the step offers **Clear it** instead of
  the form, so the next batch can go in.
- **Taking a feed back.** A feed from a batch still inside its time can be
  undone for a day, and the ml returns to the vessel. A feed marked *past its
  best* can be undone too, but the old brine never returns to a vessel.

The pump guard is unchanged. No pump, schedule or automation doses brine past
its window, and nothing in this step makes an old batch look fresh. Logging a
feed records what you did by hand. It never starts a dose.

While an enrichment soak is running, a fresh batch can only be thrown away in
full, and a soaking batch cannot be grown on.

## The brine shrimp colony

### Add it

1. Open **Settings → Cultures** and add a vessel, or pick an idle one.
2. Set **Species** to **Brine shrimp colony**.
3. Set the vessel's size and kind. **Cylinder** is a kind from 0.7.250.
4. Optional: name a temperature sensor that sits in the colony's own water.

There is one standing colony, so settings offer the species for one vessel
only. If you never add one, nothing about the colony appears anywhere.

### Start it and top it up

Start the colony in any of these ways:

- With brine in the container or the fridge bottle, tap **Start from the
  container** or **Start from the fridge bottle** on the Cultures page. The
  next step asks how much to put in and suggests an amount.
- On the Brine hatchery page tap **Where did it go?**, then enter an amount
  under **Grown on**. It is the same step. The first batch starts the colony.
- Tap **Start without an amount** when you put shrimp in some other way. With
  no brine waiting the button reads **Start the colony**. Nothing is counted
  as gone in, so a later top-up is offered as if the vessel were empty.

A later batch is a **top-up**. It can come from the container or the fridge
bottle, old or fresh. A top-up is its own line in the journal. It never moves
the feed, water change or harvest clocks. Top-ups are offered and never
reminded, because a colony may breed by itself.

The colony holds shrimp of mixed ages, so the page shows three dates and no
single age: **Started**, **Last top-up** and **Last harvest**.

### How much to put in

A whole hatch is far too many for a small vessel. **Grown on** shows **Use the
guide** with an amount in ml for every batch. It is a guide. Type any other
amount you like. The rest of the batch is fed or thrown away in the same step.

Say how much egg you hatched under **Eggs hatched**, in level teaspoons or in
grams, and the amount follows. It opens on the hatchery's guide of 2 g per
litre. What you pick is remembered for that hatchery's next batch.

For a 5 L colony and a batch of 300 ml:

| Eggs hatched | Suggested amount |
|---|---|
| ¼ teaspoon (0.6 g) | 21 ml |
| ⅓ teaspoon (0.8 g) | 16 ml |
| ½ teaspoon (1.3 g) | 10 ml |
| 1 teaspoon (2.5 g) | 5 ml |

The guide is worked out like this:

- **Target:** 2 nauplii per ml of colony vessel. Planas et al. (2017) grew
  *Artemia* to adult from 1, 2 and 3 nauplii per ml and report the middle
  density as best overall. FAO Fisheries Technical Paper 361, section 4.4,
  gives 5 per ml as the ceiling for a batch culture.
- **What the batch holds:** the eggs you hatched, at about 225,000 nauplii per
  gram, divided by the ml that carried the hatch into the container. This is an
  estimate, not a count of your batch. Eggs and hatch rates vary.
- **What a teaspoon weighs:** a level teaspoon is taken as 2.5 g. Sellers and
  hobby writers give 2 to 2.8 g, so weigh your own if you can.
- **What has already gone in:** the nauplii put in during the last 14 days.
  Older ones are counted as grown.

Two gaps are filled with a stated guess, so there is always an amount
(from 0.7.254):

- A batch hatched before 0.7.250, or not logged as a hatch, has no recorded
  volume. It counts as one full container.
- Brine put in with no estimate beside it counts as if it came from the batch
  in front of you. The step says so.

### Day to day

| Chore | What to do | Default reminder |
|---|---|---|
| **Look and feed** | Pick the colour you see, then tap **Fed** or **Skip feed**. | Daily |
| **Water change** | Change some water and log it. | 25 % every 7 days |
| **Harvest** | Net what the tank will eat and feed it straight in. Tap **Small**, **Medium** or **Large**. | Every 7 days, first one 14 days after the start |

- **Colour.** The target is **lightly coloured**, paler than the rotifers'
  green. If the water is **densely coloured**, let it clear before you feed
  again. Uneaten food and moults foul the water easily.
- **Harvest.** A harvest is logged in those three words only. It is never
  turned into a number of shrimp, a volume or a dose. It counts as a feed in
  the feeding history, where it reads "Medium harvest" and the day's total
  reads "Logged by size". It adds nothing to the live-feed liquid estimate.
  There is no fridge bottle and no pump. You can log a harvest before the
  first reminder is due. The reminder still waits its 14 days, and the tile
  then reads "harvest reminders start in" in place of "first harvest in".
- **Temperature.** With a sensor set, the page advises when the water is
  outside 25–28 °C. It is advice only.
- **Warning signs** bring the water change forward. **Crashed**, **Start
  again** and **Undo** work as they do for the other cultures. A harvest or a
  top-up cannot be undone, as with the other cultures' harvests.
- **Reminders** use the same settings and caps as the other cultures. Tap
  **Sync culture reminders** after adding the colony.

The weekly harvest and the weekly 25 % water change are starting points to
change in settings. No source read for this release gives a measured figure
for either.

### Changing an old rotifer vessel to brine

Set the vessel's species to **Brine shrimp colony** while it is not running.
The colony starts clean: no rotifer clock, sign, harvest or journal line is
shown as the colony's, and the vessel's rotifer reminders are removed. The
rotifer history is kept, not deleted. Feeds it logged stay in the feeding
history. Set the vessel back to rotifers and its history returns. Rotifers can
also start again in another vessel.

## The foods

- **Reefphyto Brine Shrimp Feed** is on the shelf presets as the colony's food.
  Its page describes a microalgae concentrate for raising brine shrimp to adult
  in about two weeks at 25–28 °C, fed daily "at a dose that keeps the culture
  water lightly but not densely coloured". It gives no dose in ml, so OpenReef
  gives none. The page says to "store refrigerated and use within three months
  of delivery". Shake before use.
- **Reefphyto Rotifer & Artemia Enrichment.** Its page says 1–5 drops per
  3 litres, enough to turn the water a light brown, 4–6 hours for *Artemia* and
  2–4 hours for rotifers, "Do not rinse before feeding", and "Use for pre-feed
  enrichment only". From 0.7.250 OpenReef says the same wherever this bottle is
  the linked enrichment. Earlier versions said 6–12 hours and to rinse.
- **Other enrichment products** keep the earlier advice to rinse, because some
  need it. Advice follows the linked bottle.
- **Your saved soak time is never changed.** If it sits outside the linked
  bottle's range, settings show a line saying so. A rotifer soak that was never
  saved now starts at 4 hours, not 6.
- **Enrichment never goes in the colony.** Netted adults soak in a separate
  small tub.

### What a shorter soak changes

- The **boost clock** still runs from the end of the soak, for the same
  length. A shorter soak only starts it sooner.
- An enriched container's **feed window** is the soak plus the hold after it.
  A 6-hour soak ends that window 6 hours earlier than a 12-hour soak.
- The optional **second dose at +10 hours** never comes due on a soak of
  10 hours or less.
- A later harvest may **join a running soak** while 6 hours of it remain, or
  half of a shorter soak. On a 6-hour soak that is 3 hours, which is under the
  page's 4.

## Sources

- Planas et al. (2017). *Ongrowing and enhancement of n-3 HUFA profile in
  adult Artemia: short- vs long-time enrichment.* Read as the abstract only,
  as indexed by AGRIS:
  <https://agris.fao.org/search/en/records/679ba4ca969e37f4376eec9b>. The full
  text was not open to read, so the 2 per ml target rests on the abstract.
- FAO Fisheries Technical Paper 361, *Manual on the Production and Use of Live
  Food for Aquaculture*, section 4.4:
  <https://www.fao.org/4/W3732E/w3732e0p.htm>
- The weight of a teaspoon of eggs:
  [Tropical Fish Hobbyist](https://www.tfhmagazine.com/articles/freshwater/a-scientific-economic-and-commonsense-approach-to-brine-shrimp-hatching)
  weighed 1½ teaspoons at 4.2 g. A
  [Seapora pack page](https://www.tailsandscales.ca/products/seapora-brine-shrimp-eggs-6-g)
  gives 1 teaspoon as 2 g.
- Reefphyto, Brine Shrimp Feed:
  <https://reefphyto.co.uk/products/brine-shrimp-feed>
- Reefphyto, Rotifer & Artemia Enrichment:
  <https://reefphyto.co.uk/products/rotifer-artemia-enrichment>
