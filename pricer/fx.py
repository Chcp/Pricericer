"""Exchange rates to AUD, from Frankfurter (frankfurter.dev): central bank reference rates, free and without a key.

Prices are stored in the currency they were read in and converted when they are shown, always at the newest rate here.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Callable

from pricer.util import fetch_json

URL = "https://api.frankfurter.dev/v2/rate/{currency}/aud"
PLAUSIBLE = (0.2, 5.0)     # AUD for one unit; anything else is a mistake in the answer, not a rate


def update_rate(con: sqlite3.Connection, currency: str = "USD", fetch: Callable = fetch_json) -> tuple[float, str]:
    """Download and store today's rate. Raises OSError or ValueError if there is no usable one."""
    answer = fetch(URL.format(currency=currency.lower()))
    try:
        rate, date = float(answer["rate"]), dt.date.fromisoformat(answer["date"]).isoformat()
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError("the exchange rate answer has changed") from e
    if not PLAUSIBLE[0] <= rate <= PLAUSIBLE[1]:
        raise ValueError(f"{rate} is not a believable {currency} rate")
    con.execute("INSERT INTO fx_rate (date, currency, aud_rate, source) VALUES (?, ?, ?, 'frankfurter.dev') "
                "ON CONFLICT(date, currency) DO UPDATE SET aud_rate = excluded.aud_rate, source = excluded.source",
                (date, currency, rate))
    con.commit()
    return rate, date


def latest_rate(con: sqlite3.Connection, currency: str = "USD") -> tuple[float, str] | None:
    """(AUD for one unit, date) or None if none was ever downloaded."""
    r = con.execute("SELECT aud_rate, date FROM fx_rate WHERE currency = ? ORDER BY date DESC LIMIT 1", (currency,)).fetchone()
    return (r[0], r[1]) if r else None
