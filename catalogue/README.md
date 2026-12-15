# OpenReef parts catalogue

`catalogue.json` lists every OpenReef hardware module: the parts to buy, the parts to print, and which other modules each one needs. The build planner, the DIY manual and the kit packing lists all read it, so they always agree.

`tests/test_catalogue.py` checks the file on every pull request.

## How it fits together

- **Modules** are what a builder picks, such as a standard pump, pH or battery backup. Each module lists its parts and prints.
- **Roles:**
  - `pick`: the builder chooses it.
  - `pulled-in`: added because a picked module `needs` it, for example any pump pulls in HIVE MIND.
  - `always`: in every build (the wall board, sleeves and covers).
- **Part lines** give one of three things:
  - `qty`: how many this module uses.
  - `uses`: counts by size from a mixed pack, such as Wago connectors.
  - `shared: true`: one pack covers the whole build, however many modules use it.
- **Conditions on a part line** (optional):
  - `with`: a list of module ids. The line counts only when the build has at least one of them. Each ESP32's polyfuse and diode come `with` battery backup.
  - `without`: a list of module ids. The line counts only when the build has none of them. Each ESP32's USB-C charger and cable come `without` battery backup, because the battery's 5 V feeds every ESP32 then. Battery backup brings one USB-C cable for flashing.
  - `note`: what the module uses the part for, such as a lead's cores and length. The planner shows it on the buy line.
- **Print lines** give `qty`, or `from_layout` when the planner counts them from the wall layout (sleeves, covers, edge plugs, wall tiles).
- **`capacity`** says how many of a module one controller can run. One HIVE MIND runs 3 standard pumps and 1 stepper pump.
- **`kit: never`** marks parts that kits leave out (18650 cells and probes). The planner lists them under "you still need".

## Prices

Each price has the shop, the pack size and the date it was read. Prices are read signed out, so they don't show Prime prices or delivery dates. A part with `to_price: true` has no checked price yet. Prices are in pounds unless the entry gives a `currency` (some parts only sell from US or EU shops, with UK import VAT and postage on top). When a part has more than one listing, the first is the pick.

The planner's totals leave postage out. Two shops' postage is worth knowing:

- **Sensors & Probes (Netherlands):** about €36 per order to the UK. This is known from a real order delivered in January 2026, so put every part from this shop in one order. Its invoice showed no VAT, so UK import VAT is assumed to be due on delivery or to the carrier.
- **Atlas Scientific (US):** doesn't publish its postage. UK import VAT is due on delivery.

`cheapest_mix: true` on a part says its listings are the same part in different pack sizes, so the planner buys the cheapest mix that covers the count (one ESP32 board on its own, two as a 2-pack, three as both). The listings must share a currency. Without it, the planner buys only the first listing.

UK only for now.

## Prints

- Every printed part is PETG.
- `grams_estimate` is the part's solid volume × 1.27 g/cm³, an upper bound.
- `grams_per` says what `grams_estimate` weighs when it isn't the whole print. The wall tile's 48 g is one 100 × 75 mm test tile, and a wall takes several, so the planner leaves the wall out of the filament total until the tile set is drawn.
- `status` is one of these:
  - `tested`: passed a test print.
  - `printed`: printed and fitted.
  - `in-test`: a test print is waiting on its result.
  - `not-designed`: not drawn yet.

The print files will be published here under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Anyone may print and change them. Selling them, or prints made from them, needs the maintainer's permission.
