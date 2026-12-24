"""Pricer desktop app: a Tkinter window over the same pipeline as the command line.

Run with `pricer-gui`, `python -m pricer.gui`, or the packaged Pricer.exe. Long jobs (catalogue download, import,
match, store update) run on a worker thread with their own database connection; what they print is streamed into
the log on the Update prices screen.

    app.py         the window: menu, header, tabs, status bar, background jobs
    search_tab.py  the price board      list_tab.py    card lists and the sale post
    update_tab.py  updates and the log  review_tab.py  listings the matcher was unsure about
    widgets.py     tables and panels    theme.py       colours and fonts
    jobs.py        the work itself      queries.py     figures read from the database
    common.py      folders and settings
"""

from pricer.gui.app import PricerApp, main

__all__ = ["PricerApp", "main"]
