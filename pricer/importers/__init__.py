"""Importers turn a site's export (CSV for now, scrapers later) into listings and observations."""

IMPORTERS = {
    "mtgmate": "pricer.importers.mtgmate",
    "gameology": "pricer.importers.gameology",
    "goodgames-fab": "pricer.importers.goodgames_fab",
}


def get_importer(name: str):
    import importlib

    if name not in IMPORTERS:
        raise KeyError(f"unknown importer {name!r}; choose from {', '.join(IMPORTERS)}")
    return importlib.import_module(IMPORTERS[name])
