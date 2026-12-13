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
- **Print lines** give `qty`, or `from_layout` when the planner counts them from the wall layout (sleeves, covers, edge plugs, wall tiles).
- **`capacity`** says how many of a module one controller can run. One HIVE MIND runs 3 standard pumps and 1 stepper pump.
- **`kit: never`** marks parts that kits leave out (18650 cells and probes). The planner lists them under "you still need".

## Prices

Each price has the shop, the pack size and the date it was read. Prices are read signed out, so they don't show Prime prices or delivery dates. A part with `to_price: true` has no checked price yet. Prices are in pounds unless the entry gives a `currency` (some parts only sell from US shops, with UK import VAT and postage on top). When a part has more than one listing, the first is the pick.

UK only for now.

## Prints

- Every printed part is PETG.
- `grams_estimate` is the part's solid volume × 1.27 g/cm³, an upper bound.
- `status` is one of these:
  - `tested`: passed a test print.
  - `printed`: printed and fitted.
  - `in-test`: a test print is waiting on its result.
  - `not-designed`: not drawn yet.

The print files will be published here under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Anyone may print and change them. Selling them, or prints made from them, needs the maintainer's permission.
