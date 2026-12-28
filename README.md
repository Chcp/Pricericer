# Pricer

A price database and desktop app for Australian Magic: The Gathering and Flesh and Blood singles. It keeps every
store's sale prices and buylist bids against one card identity, so the same printing can be compared across stores.

- Sale prices from 39 Australian stores, collected by itself (see [Store sale prices](#store-sale-prices)).
- Buylist bids from the MTG Mate and Gameology CSV exports, and the Good Games FaB sell-price sheet.
- US market prices for FaB to compare them with (see [US market prices](#us-market-prices-fab)).
- A pasted card list priced in one go, and turned into a sale post (see [Card lists](#card-lists)).
- Cards photographed with a phone or webcam, named down to the printing and priced (see [Scanning cards](#scanning-cards)).

Underneath are a SQLite database, the MTG catalogue from [Scryfall bulk data](https://scryfall.com/docs/api/bulk-data),
the FaB catalogue from [fab-cube](https://github.com/the-fab-cube/flesh-and-blood-cards) plus the newest sets from the
draft of its next release (`DRAFT` in `pricer/catalog/fabcube.py` names the branch), and a matcher that maps each store
listing to a printing with a method and confidence. The design is in
[Pricer data model and app architecture](https://claude.ai/artifact/Q8URm5jbYtoUvyotrYG2qq). Price alerts are not
built yet.

## Desktop app: Pricer.exe

A self-contained Windows app (no Python needed to run it) with five tabs:

| Tab | What it does |
| --- | --- |
| Search | One line per printing and finish: the cheapest sale price, the best cash bid and how close the two are. Open a line to see every store's sale price, stock and bids. |
| Card list | Paste a card list and get the lowest sale price and highest buylist price for every card (see [Card lists](#card-lists)). |
| Scan | Photograph a binder page, cards on a table or one card, or type their numbers. The finished list opens in Card list (see [Scanning cards](#scanning-cards)). |
| Update prices | Update the store prices, turn on the weekly run, import the buylist CSVs (chosen there or dropped in the inputs folder), refresh everything or re-match. Progress shows in the log. |
| Review | The listings the matcher was unsure about: Accept suggestion, Choose printing (searches the catalogue) or No match. Select several rows with Ctrl/Shift. |

In a search, the card you named comes first, then names that start with those words. With more than ten printings each
starts as one line (**Expand all** opens them), and at most 200 printings are shown. Double-click a store's line to open
its page in the browser. Ctrl+C, or the right-click menu, copies the picked rows to paste into a sheet.

Keys: Ctrl+F goes to the search box, Ctrl+1 to Ctrl+5 to a tab, and Ctrl+Enter prices the pasted list.

**View > Scaling bar** shows a slider (75% to 200%) that resizes the whole interface; Ctrl +, Ctrl - and
Ctrl 0 do the same from the keyboard. The size you choose is remembered.

Drag the divider between two column headings to resize a column, or double-click it to fit the contents. Widths are
remembered; in a window too small for them the columns you widened give way, the names first, so the prices stay in
view. **View > Reset column widths** restores the defaults.

Everything lives in the app's own folder: `inputs`, `reports` and `data` (the live database, `data\pricer.db`).
That is this repository when you run from source or from `dist\Pricer.exe`, and `Documents\Pricer` if the exe is moved
elsewhere. The first start of 0.2 copies the old database from `%LOCALAPPDATA%\Pricer` and leaves the original alone.
`data` is never committed to git.

Build it (needs Python 3.10+ once, for building only):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1 -Shortcut
```

This makes `dist\Pricer.exe` and, with `-Shortcut`, a Pricer shortcut on your Desktop. From source you can
also run `py -m pricer.gui`. `packaging\check_exe.ps1` checks a new exe before it takes the place of the old one: it has to
open, on an empty database of its own, and to carry the whole scan page.

## Card lists

**Card list** (or `pricer list deck.txt --out priced.csv`) reads a pasted list and finds, for every card, the lowest near
mint sale price and the highest cash bid across the stores. The summary gives both totals, what is not for sale or not
recognised, and how many cards each store would get. **Save CSV** and **Copy table** give every line with its prices.
The format is recognised by itself:

| Format | Looks like |
| --- | --- |
| Moxfield text | `1 Sol Ring (CMM) 703 *F*`. Set, number and `*F*` (foil) / `*E*` (etched) are optional; headings and `#tags` are skipped |
| FaB deck list | `3x Sink Below (red)`, with Fabrary's headings. A card id, `(WTR215)`, picks the printing |
| Pricer list | A table with a heading row, comma or tab separated: `Qty,Game,Name,Set,Number,Finish,Edition,Variant,SKU` |

The Pricer list is the exact one, for both games. A row needs a name, a set and number, or a SKU; columns may come in any
order, may be left out, and unknown ones are ignored, so most collection sheets work as they are (Moxfield's collection
CSV too). Finish is `nonfoil`, `foil`, `etched`, `standard`, `rainbow`, `cold`, `gold cold` or `any`; blank means not foil.
The saved CSV is itself a Pricer list: paste it back later to price the same cards again.

- A line that names no printing is priced as the cheapest one. Its bid is shown with a `?` and left out of the total,
  because it depends on which printing you have. **Ignore set and number** does this for the whole list.
- A name without a foil mark means the plain card. If nobody has one for sale, the cheapest foil is shown and the note says so.
- A card with no near mint copy for sale shows its cheapest played or ungraded one, marked as such.
- Quantities follow the stock and buy limits stores publish. Most publish neither, and are taken to have enough.
- Bids are cash. The CSV also has the same store's credit price.

**Sale post** (or `--post post.txt`) turns the priced list into plain text for Facebook, a forum or a chat. Cards are grouped
by foil and non-foil, then by treatment (showcase, borderless, extended art, Marvel ...), each with its set or card id,
edition and lowest store price, with a subtotal per group and a total at the end:

```
FOR SALE: 3 cards, prices in AUD

RAINBOW FOIL (1 card, $9.00)
1x Spinal Crush (red) - WTR044 Unlimited - $9.00

NON-FOIL (2 cards, $3.00)
2x Spinal Crush (red) - WTR044 Unlimited - $1.50 each

TOTAL: 3 cards, $12.00
```

The text can be changed before you copy it. Cards no store sells say "ask for price". Above the text it says which lines to
check, such as those whose edition the list does not give: they are priced as the cheapest one.

## Scanning cards

There are three ways in, all on the **Scan** tab or the command line. Each ends in the same list, with every card tied to its
exact printing.

**The scan page.** **Scan on this PC** opens it in your browser: drop photos on it, paste one, choose them, or use the webcam,
which adds each card you show it by itself. **Let my phone connect** shows a code for a phone on the same Wi-Fi; there the
phone's own camera app takes the pictures. A photo can hold one card or fifty, in a binder, in sleeves or loose, any way up.

- Every card gets a mark: a tick (sure), a question (which printing is it?) or a dash (not recognised). One tap answers a
  question, and the same answer can be used for the other cards from that set. A stamped promo and a copy from The List carry
  the number of the normal card, so Pricer also asks when those sell for quite another price, and says what to look for. It
  always asks about a Magic card that also exists as a numbered copy (123/500), because that one is worth far more.
- The lowest and next-lowest store prices stand beside each card, with a warning when the lowest is under half of the next.
- **Selling**, **Buying** (what to offer, a share of the lowest price that you choose) and **Binder** (page and pocket of
  every card) change what is shown, not what was scanned.
- **Send to Pricer** opens the list in Card list. The cards stay on the page until you start a new batch, also when the
  browser is closed. **Settings > Save as a file** gives the same list as a CSV.
- Once loaded, the page works without the PC, prices and all. Away from home keep it open on the phone, and send the list when
  you are back. If the phone's browser drops the page, it can only be opened again on your Wi-Fi.
- For good results lay the cards flat, fill the frame and keep glare off the bottom left corner. The small print there tells
  reprints and editions apart; when it cannot be read, Pricer asks. A foil can only be told from a sharp photo of a Magic card
  (the star in its small print), so set the finish per photo or per card.
- Where glare hides something, take a second photo of the same page from another side. The page notices the repeat, and
  **Improve Photo 1** takes over the cards that the second photo shows better.

**Typing.** `WTR043`, `mh3 123 f x2` or part of a name, then Enter. After that `124` is enough for the next card of the set.
The scan page has the same box.

**A folder of photos.** `pricer scan photos --out scanned.csv` names every card on every photo in a folder. It needs two
packages (`py -m pip install -e ".[scan]"`). A card it is unsure of keeps its likeliest printing and a note with the others.

How it works: nothing is sent to anyone. Photos are read on the device that shows the page, by five small recognisers that
come with Pricer (0.4 MB) and fingerprints of 87,100 card pictures (6 MB). The picture proposes which card it is and the printed
number decides which printing. The top of the card helps: its coloured strip tells the red, yellow and blue version of a Flesh
and Blood card apart, and its border a white-bordered Magic reprint from the original. Magic cards from before mid-1998 carry no
number: Pricer puts the printing with the likeliest colours first and asks. The page also gets the catalogue and the latest
prices in one file (about 1.6 MB), made again after a price update. When a new set is in the catalogue, the page fetches its
small pictures from Scryfall or Legend Story Studios once and learns them by itself.

The page is only for you: its address holds a secret that changes each time Pricer starts, phones are let in only while the
code is shown, and Pricer closes it when it closes. If the phone does not reach it, Windows treats your Wi-Fi as public: set
it to Private under Settings > Network and internet, and allow Pricer in the firewall if Windows asks.

## Store sale prices

**Update prices > Update store prices** (or `pricer update-stores`) reads what every store in
[`pricer/stores.py`](pricer/stores.py), MTG Mate and MagicCards.com.au have in stock, MTG and FaB singles, and matches it to the catalogue. Tick
**Update every week by itself** to have Windows run it on Sundays at 9:00, or as soon as the PC is next on; Pricer does
not need to be open. Its log is `reports\store_update.log`.

```powershell
pricer stores                                  # the stores and their ids
pricer update-stores                           # all of them
pricer update-stores --store progamers --store ronin --game mtg
```

In the search, stores are listed cheapest first. Prices are near mint unless marked `LP`, `MP`, `HP`, `DMG` or `ungraded`
(Guf, Playmantis and FAB Wombat do not state a condition), and `lowest` marks the lowest near mint price where at least two
stores have one. Only English copies in stock count: when a card sells, its price leaves the search at the next update.

How it reads: these stores run on Shopify, which publishes each collection as JSON. Pricer asks one store for about one
page a second, slows down when told to, and leaves a store that stops answering (or takes over 30 minutes) for the next
update, keeping the prices it has. A collection shows at most 25,000 products, sold-out ones included, so the biggest
stores are asked through Shopify's public Storefront API instead (`mtg_types` and `fab_types` in `pricer/stores.py`): it
lists only what is in stock and has no such end. If a store is still read in part, the log says `PARTIAL` with the
numbers, and a card that was not read is kept for three weeks before it counts as sold. Stock counts are not published,
only whether a card is in stock.

**MTG Mate and MagicCards.com.au** ask automatic readers to wait 60 and 10 seconds between pages, so a full read takes
about 12 and 4 hours. They are read a set at a time, never-read and oldest sets first: for 15 minutes when you press the
button, for up to 13 hours in the weekly run (`--slow-minutes` sets it on the command line). A run that is cut short
carries on where it stopped. Both publish stock counts.

To add a Shopify store, add one line to `pricer/stores.py` with the collections that hold its singles. Left out: The
Games Cube, whose robots.txt refuses every automatic reader but Google, and Decked Out Gaming, whose robots.txt
refuses every page of a card list after the first.

## US market prices (FaB)

The same update reads TCGplayer's market price for every FaB single from [TCGCSV](https://tcgcsv.com), a daily copy that
is free for programs to use, and the day's USD rate from [Frankfurter](https://frankfurter.dev). They show in the
search on a line of their own called `TCGplayer (US market)`, below the stores: the price in AUD with the US price beside it.

- It is what the card has been selling for in the US, before postage, GST and the bank's margin. It is a reference, not a
  store: it is never marked `lowest`, and card lists leave it out.
- Prices are stored in USD and converted when shown, at the newest rate. The line above the table says which rate and date.
- A card with too few sales has no market price, and none is shown.
- Each printing shows one US price. When two TCGplayer products land on one printing, the better match is kept and the other goes
  to Review.
- `pricer update-stores --store tcgplayer` reads only these, in a minute or two. TCGCSV changes once a day and asks not to be read
  more often, so a second read on one day does nothing.

[FaBStocks](https://www.fabstocks.net) is not read: its terms forbid collecting data with a program without written consent.

## Quick start on Windows: Pricer.bat

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/windows/)
   (tick "Add python.exe to PATH"). Nothing else is needed.
2. Download this repository (green **Code** button > **Download ZIP**) and unzip it, or clone it.
3. Put the store exports in the `inputs` folder with these names: `mtgmate_buylist.csv`,
   `gameology_buylist.csv`, `goodgames_fab_sell.csv`.
4. Double-click **Pricer.bat** and pick from the menu:

   | Option | What it does |
   | --- | --- |
   | 1 | Full refresh: download the card catalogues, import the CSVs in `inputs`, match, write the report |
   | 2 | Search a card: every store's buy and sell price for each printing and finish |
   | 3 | Re-match and rewrite the report without downloading anything |
   | 4 | Save your decisions from an edited review queue CSV |
   | 5 / 6 / 7 | Open the latest report, the reports folder, the inputs folder |
   | 8 | Update store sale prices from the web |

## Install on Windows (command line)

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/windows/)
   (tick "Add python.exe to PATH").
2. In a terminal in this folder:

   ```powershell
   py -m pip install -e .
   ```

   No third-party packages are needed; `pricer` uses only the Python standard library (`pricer scan` is the exception).

The database lives at `data\pricer.db` in this folder (set `PRICER_HOME` or pass `--db` to change it).
Downloaded catalogues are cached next to it under `catalogue\`.

## Run from the command line

Download both catalogues, import the three exports, match and write the report in one go:

```powershell
pricer phase1 --mtgmate mtgmate_buylist.csv --gameology gameology_buylist.csv --gg-fab goodgames_fab_sell.csv
```

The Scryfall download (gzipped JSON Lines, about 55 MB) takes a minute or two; the rest runs in well under a minute.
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
pricer list deck.txt --out priced.csv       # lowest sale and highest bid for every card on a list
pricer scan photos --out scanned.csv        # every card on the photos in a folder, as such a list
pricer search jace mind sculptor            # each site's latest NM buy and sell for matching cards
```

Importing the same file twice writes no new price rows: observations are change-only, so the
database stores a price history without weekly duplicates.

### Inputs

| Source | File | Notes |
| --- | --- | --- |
| MTG Mate buylist | CSV as scraped: Set, Set code, Card, Finish, Rarity, Cash (AUD), Store credit (AUD), # they'll buy at this price, Set release date | The quantity column may also be called `MTG Mate qty`; the import stops if neither is there. A split export (`mtgmate_buylist_part2.csv`, `_part3` ...) loads with the main file. Variant and often collector number are inside the card name, e.g. `Glen Elendra Archmage (Borderless 115)` |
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
| `site` | Store or market (seeded with the stores in `pricer/stores.py`, MTG Mate, MagicCards.com.au, Card Merchant, and TCGplayer as anchor) |
| `listing` | A store's own product, with its raw title, set, variant, collector number and finish |
| `listing_match` | Listing -> SKU, with status (matched / review / unmatched), method, confidence and reason |
| `observation` | A price on a listing: side (`sell`, `buy_cash`, `buy_credit`), condition, language, price in native currency, qty (stock, or how many a store will buy; 0 = not buying). Change-only |
| `fx_rate`, `my_inventory`, `scrape_run`, `set_alias` | AUD per unit of a currency by date, your cards, import/scrape health log, site set-code mappings |

## How matching works

The matcher stops at the first rung that gives one answer:

1. **Multiverse ID** (0.99): Wizards' own database ID, whenever the store's export has a `Multiverse ID` column. It
   outranks everything below. If the ID belongs to a card with another name, the row goes to review.
   Many promos and tokens have no Multiverse ID, and foil and nonfoil copies can share one, so the SKU is still
   Scryfall printing + finish underneath.
2. **Set + collector number** (0.97): from Gameology's Collector # column, or parsed out of MTG Mate
   names such as `(Showcase 428)` or The List's `(PLS-77)`.
3. **Set + flavour name** (0.92): Star Trek, Marvel and similar alternate names, e.g.
   `Mutavault (Galactic Menagerie)`.
4. **Set + name + variant tags** (0.9): borderless, extended art, showcase, retro frame, full art,
   Japanese, serialised and special foils (surge, galaxy, halo, textured, ...) compared with
   Scryfall's border, frame effects and promo types. A plain listing prefers the plain printing.
   Same-frame alternate arts (basic lands) take the first printing at 0.8.
5. **Fuzzy name within the set** (0.65, review).

FaB uses TCGplayer's product id for TCGplayer's own prices, and otherwise the card id (e.g. `ROS254`) plus foiling, edition (1st / unlimited / alpha) and art
variation (Marvel, extended art). Sets are resolved from the site's set code, the `set_alias`
table, then the set name, then the names stores use instead (`Commander: Kaldheim`, `Promo Pack: ...`, see
`pricer/match/setnames.py`). Anything under 0.8 goes to the review queue.

## Tests

```powershell
py -m pip install -e ".[dev]"
py -m pytest
```

GitHub Actions runs the tests on Windows and Ubuntu, and a lint check (`ruff check`). With Node.js installed, the tests also
run the scan page's own recogniser and hold the Python copy to the same answers.
