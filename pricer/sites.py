"""Known sites. Seeded into the site table on first run; edit the table to change them."""

from __future__ import annotations

import sqlite3

from pricer.stores import STORES

SITES = [
    # site_id, name, country, currency, platform, url, gst_included, credit_multiplier, login_required, anchor, notes
    ("mtgmate", "MTG Mate", "AU", "AUD", "custom", "https://www.mtgmate.com.au", 1, 1.25, 1, 0,
     "Buylist needs login. Buy qty = how many they will buy at that price."),
    ("gameology", "Gameology", "AU", "AUD", "storepass", "https://buylist.gameology.com.au", 1, 1.15, 0, 0,
     "Storepass buylist; single price per card, cash or credit."),
    ("goodgames", "Good Games", "AU", "AUD", "custom", "https://tcg.goodgames.com.au", 1, None, 0, 0,
     "Buylist via Game Locker kiosk (buylist.goodgames.com.au)."),
    ("magiccards", "MagicCards.com.au", "AU", "AUD", "custom", "https://magiccards.com.au", 1, None, 0, 0, "Sydney NSW."),
    ("cardmerchant", "Card Merchant", "NZ", "NZD", "shopify", None, None, None, 0, 0, None),
    ("tcgplayer", "TCGplayer", "US", "USD", "marketplace", "https://www.tcgplayer.com", 0, None, 0, 1,
     "Market anchor only."),
]


def seed_sites(con: sqlite3.Connection) -> None:
    con.execute("UPDATE site SET url = 'https://www.flukeandbox.com' WHERE url = 'https://flukeandbox.com.au'")  # was wrong
    con.executemany(
        """INSERT OR IGNORE INTO site (site_id, name, country, currency, platform, url, gst_included,
               credit_multiplier, login_required, is_market_anchor, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        SITES + [(s.site_id, s.name, "AU", "AUD", "shopify", s.url, 1, None, 0, 0, s.notes or None) for s in STORES],
    )
