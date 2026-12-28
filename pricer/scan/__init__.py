"""Card scanning: from a photo of cards to a priced card list.

A page that Pricer serves (`server`, `web/`) finds and names the cards in the browser, on the PC or on a phone. It works
from three files: the recognisers and the picture fingerprints that come with Pricer (`data/`), and a compact copy of
the catalogue with today's prices that `pack` makes from the database. `quick` is the same job by keyboard, and
`engine` is the recogniser in Python for whole folders of photos and for checking the browser's copy.
"""
