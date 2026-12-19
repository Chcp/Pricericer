# Pricer

A local price database for Australian Magic: The Gathering and Flesh and Blood stores. It keeps every
store's buy and sell prices against one canonical card identity, so the same printing can be compared
across sites.

This is **Phase 1 (Foundation)** of the design in
[Pricer data model and app architecture](https://claude.ai/artifact/Q8URm5jbYtoUvyotrYG2qq):

- a SQLite database with the proposed schema,
- the MTG catalogue from [Scryfall bulk data](https://scryfall.com/docs/api/bulk-data) and the FaB
  catalogue from [fab-cube](https://github.com/the-fab-cube/flesh-and-blood-cards),
- importers for the MTG Mate and Gameology buylist CSVs and the Good Games FaB sell-price sheet,
- a matcher that maps each store listing to a catalogue SKU with a method and confidence,
- a match report and a review queue for the rows the matcher is unsure about.

Collectors (scrapers), the Pricer search UI, FX, alerts and weekly scheduling come in later phases.

## Install on Windows

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/windows/)
   (tick "Add python.exe to PATH").
2. In a terminal in this folder:

   ```powershell
   py -m pip install -e .
   ```

   No third-party packages are needed; `pricer` uses only the Python standard library.

The database lives at `%LOCALAPPDATA%\Pricer\pricer.db` (set `PRICER_HOME` or pass `--db` to change it).
Downloaded catalogues are cached next to it under `catalogue\`.

## Run Phase 1

Download both catalogues, import the three exports, match and write the report in one go:

```powershell
pricer phase1 --mtgmate mtgmate_buylist.csv --gameology gameology_buylist.csv --gg-fab goodgames_fab_sell.csv
```

The Scryfall download (gzipped JSON Lines, about 100 MB) takes a minute or two; the rest runs in well under a minute.
Output goes to `reports\`:

- `match_report_<date>.md`: match rate per site (target 95%), how rows matched, overlap between
  sites, MTG Mate vs Gameology cash bids on the same card, unknown set codes, and a sample of the
  review queue.
- `review_queue_<date>.csv`: every row below 0.8 confidence or unmatched, with the suggested printing.

The steps can also be run one at a time:

```powershell
pricer catalogue all                        # or: mtg | fab   (add --cards-file to use a local file)
pricer import mtgmate mtgmate_buylist.csv
pricer import gameology gameology_buylist.csv
pricer import goodgames-fab goodgames_fab_sell.csv
pricer match
pricer report
pricer search jace mind sculptor            # each site's latest NM buy and sell for matching cards
```

Importing the same file twice writes no new price rows: observations are change-only, so the
database stores a price history without weekly duplicates.

### Inputs

| Source | File | Notes |
| --- | --- | --- |
| MTG Mate buylist | CSV as scraped: Set, Set code, Card, Finish, Rarity, Cash (AUD), Store credit (AUD), # they'll buy at this price, Set release date | Variant and often collector number are inside the card name, e.g. `Glen Elendra Archmage (Borderless 115)` |
| Gameology buylist | CSV as scraped: Set, Set code, Card, Variant, Collector #, Finish, ... Gameology sell price (AUD), Gameology stock | Also gives Gameology's sell price and stock |
| Good Games FaB | The "FaB sell prices" Google Sheet downloaded as CSV | NM/LP/MP/HP/Damaged sell prices; the Card/Printing/Set code/Finish/Qty columns are also loaded as your selling list (`my_inventory`) |

## Reviewing matches

Open the review queue CSV in Excel, and in `decision_sku_id` type one of:

- `ok` to accept the suggested printing,
- another `sku_id` (look one up with `pricer search`),
- `none` if the listing has no catalogue match.

Then save and run:

```powershell
pricer review-import reports\review_queue_<date>.csv
```

Decisions are stored with `reviewed = 1` and are never overwritten by later match runs.

If a store uses a set code Scryfall does not know (the report lists them), map it once:

```powershell
pricer alias mtgmate PLG25 plg25
pricer match
```

## Data model

| Table | One row per |
| --- | --- |
| `card_set` | Set, both games |
| `printing` | Card printing. MTG id = Scryfall id; FaB id = fab-cube printing `unique_id` |
| `sku` | Printing x finish: `mtg:<scryfall id>:<nonfoil/foil/etched>`, `fab:<printing id>` (FaB foiling is part of the printing) |
| `site` | Store or market (seeded with MTG Mate, Gameology, Good Games, Fluke and Box, Card Merchant, TCGplayer as anchor) |
| `listing` | A store's own product, with its raw title, set, variant, collector number and finish |
| `listing_match` | Listing -> SKU, with status (matched / review / unmatched), method, confidence and reason |
| `observation` | A price on a listing: side (`sell`, `buy_cash`, `buy_credit`), condition, language, price in native currency, qty (stock, or how many a store will buy; 0 = not buying). Change-only |
| `fx_rate`, `my_inventory`, `scrape_run`, `set_alias` | FX rates (Phase 3), your cards, import/scrape health log, site set-code mappings |

## How matching works

The matcher stops at the first rung that gives one answer:

1. **Set + collector number** (0.97): from Gameology's Collector # column, or parsed out of MTG Mate
   names such as `(Showcase 428)` or The List's `(PLS-77)`.
2. **Set + flavour name** (0.92): Star Trek, Marvel and similar alternate names, e.g.
   `Mutavault (Galactic Menagerie)`.
3. **Set + name + variant tags** (0.9): borderless, extended art, showcase, retro frame, full art,
   Japanese, serialised and special foils (surge, galaxy, halo, textured, ...) compared with
   Scryfall's border, frame effects and promo types. A plain listing prefers the plain printing.
   Same-frame alternate arts (basic lands) take the first printing at 0.8.
4. **Fuzzy name within the set** (0.65, review).

FaB uses the card id (e.g. `ROS254`) plus foiling, edition (1st / unlimited / alpha) and art
variation (Marvel, extended art). Sets are resolved from the site's set code, the `set_alias`
table, then the set name. Anything under 0.8 goes to the review queue.

## Tests

```powershell
py -m pip install -e ".[dev]"
py -m pytest
```

GitHub Actions runs the tests on Windows and Ubuntu.
