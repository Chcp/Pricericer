"""Turn one store product into listings Pricer can match: one listing per card and finish, one price per condition.

The stores share a shop system but not a way of writing cards. The styles seen (Dec 2026):

  title  Skullclamp (Borderless) [Set]                          SKU  SET-123-EN-NF-1
         Skullclamp (Borderless) (SET-123) - Set Foil                MTG-SET-123-F-AB12CD34EF-1
         Skullclamp [Set]                                            MTG-EN-SET-123-FO-1
         Skullclamp (SET - 123) - Set - Rare - Normal                SET123Foil
         Skullclamp 123/300 (Set)  - Borderless Foil                 (random)
         Skullclamp (Borderless) (123) [Set]                         (number)
         Skullclamp (Borderless)                                     SET-0123, foil FSET-0123
         Skullclamp (Extended Art) - Set                             SNG-SET-123-R-NM

Flesh and Blood is simpler: every listing carries the card's own id (WTR018) in the title or the SKU.
"""

from __future__ import annotations

import re

from pricer.importers.common import Price, RawListing
from pricer.match.fab import parse_text
from pricer.stores import Store
from pricer.util import norm_name, parse_money

# ---- condition, language, finish ------------------------------------------------------------------------------

_CONDITIONS = [
    ("DMG", r"damaged|dmg|poor"),
    ("HP", r"heavily played|heavy play(?:ed)?|hp"),
    ("MP", r"moderately played|moderate play|played|mp|good"),
    ("LP", r"lightly played|light(?:ly)? play(?:ed)?|slightly played|excellent|lp|sp"),
    ("NM", r"near mint|mint|nm(?:/m)?|m/nm"),
]
_LANGUAGES = ("japanese", "chinese", "korean", "german", "french", "italian", "spanish", "portuguese", "russian",
              "non english", "simplified", "traditional")
_NOT_SINGLES = re.compile(r"sealed|booster|\bdecks?\b|\bbox(?:es)?\b|sleeves|playmats?|accessor|supplies|bundle|binder|"
                          r"\bdice\b|\bpacks?\b", re.I)
_OTHER_GAMES = re.compile(r"pok[eé]mon|yu-?gi-?oh|lorcana|one piece|digimon|star wars|riftbound|dragon ball|gundam|"
                          r"sorcery|weiss|vanguard|final fantasy tcg", re.I)


def condition(text: str) -> str | None:
    t = text.lower().replace("-", " ")
    # "Lightly Played" also contains "Played", so the longer wordings are looked for first
    for code in ("HP", "LP", "DMG"):
        if re.search(rf"\b(?:{dict(_CONDITIONS)[code]})\b", t):
            return code
    for code in ("MP", "NM"):
        if re.search(rf"\b(?:{dict(_CONDITIONS)[code]})\b", t):
            return code
    return None


def _foreign(text: str) -> bool:
    t = text.lower().replace("-", " ")
    return any(re.search(rf"\b{w}\b", t) for w in _LANGUAGES)


def _tags(p: dict) -> list[str]:
    t = p.get("tags") or []
    return [x.strip() for x in t.split(",")] if isinstance(t, str) else list(t)


def _tag_value(tags: list[str], key: str) -> str | None:
    """'Set_Kaldheim' or 'Set: Kaldheim' -> 'Kaldheim'."""
    for t in tags:
        m = re.match(rf"{key}\s*[_:]\s*(.+)$", t)
        if m:
            return m.group(1).strip()
    return None


# ---- MTG ------------------------------------------------------------------------------------------------------

_NUM = r"\d+[a-z★†]?"
_FOIL_CODES = {"FO": "foil", "F": "foil", "NF": "nonfoil", "NO": "nonfoil", "EF": "etched", "ET": "etched"}
_SKU_LIST = re.compile(rf"^MTG-(?:LIST|PLST)-([A-Z0-9]{{3,5}})-({_NUM})(?:-|$)", re.I)
_SKU_SORTSWIFT = re.compile(r"^MTG-([A-Z]{2})-([A-Z0-9]{2,6})(?:__[A-Z0-9]+)?-(?:(.+)-)?(NO|FO|EF|ET)-\d+$", re.I)
_SKU_MTG = re.compile(rf"^MTG-([A-Z0-9]{{2,6}})(?:-({_NUM})(?:\s*//\s*\d+)?)?(?:-(F|EF|NF))?(?:-RAND)?"
                      r"(?:-[A-Z0-9]{8,12})?(?:-\d{1,2})?$", re.I)
_SKU_BINDER = re.compile(rf"^([A-Z0-9_]{{2,6}})-({_NUM})(?:\s*//\s*\d+)?(?:-[^-]+)*?-([A-Z]{{2}})-(NF|FO|EF|ET)-\d+$", re.I)
_SKU_SHORT = re.compile(rf"^([A-Z0-9]{{3,6}})-({_NUM})$")

_IN_SET_NUM = re.compile(rf"\(\s*([A-Z0-9]{{2,6}})\s?[- ]\s?({_NUM})\s*\)")
_SQUARE_SET = re.compile(r"\[([^\[\]]+)\]")
_NAME_NUM_SET = re.compile(rf"^(?P<name>.+?)\s+(?P<num>(?:[A-Z0-9]{{3,4}}-)?{_NUM})(?:/\S+)?\s+\((?P<set>(?:[^()]|\([^()]*\))+)\)"
                           r"(?:\s*-\s*(?P<variant>.+))?$")
_NAME_SET_DASH = re.compile(r"^(?P<name>.+?)\s+\((?P<set>[^()]+)\)\s{1,3}-\s+(?P<variant>.+)$")
_NAME_SET = re.compile(r"^(?P<name>.+)\s+\((?P<set>(?:[^()]|\([^()]*\))+)\)(?:\s*-\s+(?P<variant>.+))?$")
_PAREN_NUM_SET = re.compile(rf"\s*\(({_NUM})\)\s*\(([^()]*[^()\d][^()]*)\)\s*$")
_RARITY = r"(?:common|uncommon|rare|mythic(?: rare)?|land|special|bonus|promo|token|basic land)"


class _Mtg:
    """What a product title and its tags say, before the individual variants are looked at."""

    def __init__(self, p: dict, tags: list[str]):
        title = re.sub(r"\s+", " ", (p.get("title") or "").replace("\u00a0", " ")).strip()
        self.code = self.number = self.set_name = None
        self.variant: list[str] = []
        self.finish: str | None = None
        t = re.sub(r"\s*-\s*Magic:? The Gathering$", "", title, flags=re.I)

        m = re.search(rf"\s+-\s+{_RARITY}\s+-\s+(normal|foil|etched(?: foil)?)$", t, re.I)
        if m:                                                   # "... - Set - Rare - Normal"
            t = t[:m.start()]
        m = _PAREN_NUM_SET.search(t)
        if m:                                                   # "Name (Showcase) (519) (Set)"
            self.number, self.set_name = m.group(1), m.group(2).strip()
            t = t[:m.start()]
        m = None if m else _NAME_NUM_SET.match(t)
        if m and "[" not in t and not _IN_SET_NUM.search(t):    # "Name 123/300 (Set) - Borderless Foil"
            self.number, self.set_name = m["num"], m["set"]
            self.variant.append(m["variant"] or "")
            t = m["name"]
        elif p.get("product_type") == "Magic: The Gathering TCG" and "[" not in t and (m := _NAME_SET.match(t)):
            self.set_name = m["set"]                            # the same style without a number: "Name  (Set)  - Foil"
            self.variant.append(m["variant"] or "")
            t = m["name"]
        else:
            m = _IN_SET_NUM.search(t)
            if m:                                               # "(SET-123)"
                self.code, self.number = m.group(1), m.group(2)
                t = (t[:m.start()].rstrip() + " " + t[m.end():].lstrip()).strip()
            sq = _SQUARE_SET.findall(t)
            if sq:                                              # "[Set]"
                self.set_name = sq[-1].strip()
                tail = t.rsplit("]", 1)[1].strip(" -")
                if tail:
                    self.variant.append(tail)
                t = t[:t.index("[")].strip() or t.rsplit("]", 1)[1].strip()
            elif not self.set_name:
                t = self._dash_set(t, p, tags)
        # whatever is still in brackets after the name describes the printing
        m = re.match(r"^(.+?)\s*((?:\([^()]*\)\s*)+)$", t)
        if m:
            groups = re.findall(r"\(([^()]*)\)", m.group(2))
            t = m.group(1)
            if not self.number:
                self.number = next((g.strip() for g in groups if re.fullmatch(_NUM, g.strip())), None)
            groups = [g for g in groups if not re.fullmatch(_NUM, g.strip())]
            self.variant = groups + self.variant
        tag_set = _tag_value(tags, "Set") or _tag_value(tags, "Single Card Set")
        self.set_name = self.set_name or tag_set
        self.name = t.strip(" -")
        text = " ".join([title, *(v for v in self.variant if v)])
        printing = (_tag_value(tags, "Printing") or "").lower()
        if re.search(r"\betched\b", text, re.I):
            self.finish = "etched"
        elif re.search(r"\bfoil\b(?!\s*etched)", " ".join(v for v in self.variant if v), re.I) or printing == "foil":
            self.finish = "foil"
        elif printing in ("non-foil", "nonfoil"):
            self.finish = "nonfoil"

    def _dash_set(self, t: str, p: dict, tags: list[str]) -> str:
        """'Name (Variant) - Set' and 'Name - Set Foil'."""
        if " - " not in t:
            return t
        head, tail = t.rsplit(" - ", 1)
        foil = re.search(r"\s+(foil|etched foil)$", tail, re.I)
        if foil:
            tail = tail[:foil.start()]
            self.variant.append(foil.group(1))
        m = _NAME_SET_DASH.match(t)
        tag_set = _tag_value(tags, "Set")
        if m and tag_set and norm_name(m["set"]) == norm_name(tag_set):   # "Name (Set)  - Foil"
            self.set_name = m["set"]
            self.variant.append(m["variant"])
            return m["name"]
        self.set_name = tail.strip()
        return head.strip()


def _mtg_sku(sku: str) -> tuple[str | None, str | None, str | None, str | None]:
    """(set code, collector number, finish, language) as far as the SKU tells."""
    m = _SKU_LIST.match(sku)
    if m:
        return "plst", f"{m.group(1).upper()}-{m.group(2)}", None, None
    m = _SKU_SORTSWIFT.match(sku)
    if m:
        num = m.group(3) if m.group(3) and re.fullmatch(_NUM, m.group(3), re.I) else None
        return m.group(2), num, _FOIL_CODES[m.group(4).upper()], m.group(1).upper()
    m = _SKU_BINDER.match(sku)
    if m:
        return m.group(1), m.group(2), _FOIL_CODES[m.group(4).upper()], m.group(3).upper()
    m = _SKU_MTG.match(sku)
    if m and m.group(1).upper() != "MTG":
        return m.group(1), m.group(2), _FOIL_CODES.get((m.group(3) or "").upper()), None
    m = _SKU_SHORT.match(sku)
    if m:
        return m.group(1), m.group(2), None, None
    return None, None, None, None


def _variant_finish(vt: str) -> str | None:
    t = vt.lower()
    if "etched" in t:
        return "etched"
    if re.search(r"non-?\s?foil|\bnormal\b", t):
        return "nonfoil"
    if re.search(r"foil|\bholo", t):
        return "foil"
    return None


def parse_mtg(store: Store, p: dict) -> list[RawListing]:
    tags = _tags(p)
    kind = f"{p.get('product_type') or ''}"
    if _NOT_SINGLES.search(kind) or _OTHER_GAMES.search(f"{kind} {p.get('vendor') or ''}"):
        return []
    title = p.get("title") or ""
    if re.search(r"\b(?:signed|graded|psa \d+|bgs|cgc|artist proof|misprint|double[- ]sided token|art card|oversized?)\b", title, re.I) or _foreign_title(title):
        return []
    base = _Mtg(p, tags)
    out: dict[str, RawListing] = {}
    for v in p.get("variants") or []:
        price = parse_money(v.get("price"))
        vt = v.get("title") or ""
        if not v.get("available") or not price or price <= 0 or _foreign(vt):
            continue
        sku = (v.get("sku") or "").strip()
        code, number, sku_finish, lang = _mtg_sku(sku)
        if lang and lang != "EN":
            continue
        finish = _variant_finish(vt) or sku_finish or base.finish or "nonfoil"
        if finish == "foil" and base.finish == "etched":
            finish = "etched"
        set_name = base.set_name
        m = re.match(r"^(.*?)\s*\[([^\]]*)\]\s*(?:\[[^\]]*\])*$", vt)       # "The Hobbit [MYTHIC RARE FOIL] [Near Mint]"
        if m and m.group(1):
            set_name = m.group(1)
        if sku.upper().startswith("SNG-"):                                   # Ozzie: the number is a tag or in the SKU
            code = None
            parts = sku.split("-")
            nums = [t for t in tags if re.fullmatch(r"\d{1,4}[a-z]?", t)]
            number = nums[0] if len(nums) == 1 else next((x for x in parts[2:-1] if re.fullmatch(r"\d{1,4}", x)), None)
        elif _SKU_SHORT.match(sku) and finish == "foil" and len(code) >= 4 and code.startswith("F"):
            code = code[1:]                                                  # Playmantis: foil FDN is FFDN
        code = base.code or code
        number = base.number or number
        if (code or "").upper() in ("LIST", "PLST") and base.set_name and number and "-" not in number:
            code = "plst"
        if not code and not set_name:
            continue                                                         # not a card we can place
        variant = ", ".join(x for x in base.variant if x and x.strip())
        _add(out, store, p, finish, finish, v, vt, price, RawListing(
            site_key="", raw_title=base.name, raw_set=set_name, raw_set_code=code.upper() if code else None,
            raw_variant=variant or None, raw_collector_number=number, raw_finish=finish))
    return list(out.values())


def _foreign_title(title: str) -> bool:
    """'... - Near Mint, Italian' or '(Japanese)'. 'Japanese' beside another word is an art style, not a language."""
    m = re.search(r"(?:near mint|played|foil),\s*(\w+)\s*$", title, re.I)
    if m and _foreign(m.group(1)):
        return True
    return any(_foreign(g) and len(g.split()) == 1 and not re.match(r"japanese$", g, re.I)
               for g in re.findall(r"\(([^()]*)\)", title))


# ---- Flesh and Blood ------------------------------------------------------------------------------------------

_FAB_ID = re.compile(r"(?<![A-Z0-9])([A-Z0-9]{3}\d{3})(?![0-9])")
_FAB_EDITION = (("1E", "1st edition"), ("UE", "unlimited"), ("UN", "unlimited"), ("UR", "unlimited"),
                ("AP", "alpha"), ("U", "unlimited"))
_FAB_FINISH = {"N": "Normal", "NO": "Normal", "REG": "Normal", "O": "Normal", "R": "Rainbow Foil", "RF": "Rainbow Foil",
               "F": "Rainbow Foil", "C": "Cold Foil", "CF": "Cold Foil", "GF": "Gold Foil"}
_FAB_SKU_CODE = re.compile(r"-(REG|1ENO|1ERF|1ECF|APRF|APCF|APNO|UNO|URF|UCF|UEN|UER|UERF|UECF|1EN|1ER|1EC|NO|RF|CF|GF|N)"
                           r"(?=-|$)", re.I)


def _fab_sku_words(sku: str) -> tuple[str | None, str | None]:
    """(finish, edition) from codes such as REG, 1ERF or UNO."""
    m = _FAB_SKU_CODE.search(sku)
    if not m:
        return None, None
    code, edition = m.group(1).upper(), None
    if code in _FAB_FINISH:
        return _FAB_FINISH[code], None
    for prefix, name in _FAB_EDITION:
        if code.startswith(prefix) and code[len(prefix):] in _FAB_FINISH:
            return _FAB_FINISH[code[len(prefix):]], name
    return None, edition


_FAB_NAMES = {"rainbow": "Rainbow Foil", "cold": "Cold Foil", "gold_cold": "Gold Foil", "standard": "Normal"}
_FAB_EDITIONS = {"first": "1st edition", "unlimited": "unlimited", "alpha": "alpha"}


def parse_fab(store: Store, p: dict) -> list[RawListing]:
    tags = _tags(p)
    kind = p.get("product_type") or ""
    if _NOT_SINGLES.search(kind):
        return []
    title = re.sub(r"\s+", " ", p.get("title") or "").strip()
    if re.search(r"\b(?:signed|graded|psa \d+|bgs|cgc|playset|\d+x)\b", title, re.I) or _foreign_title(title):
        return []
    skus = " ".join((v.get("sku") or "") for v in p.get("variants") or []).upper()
    m = _FAB_ID.search(title.upper()) or _FAB_ID.search(skus)
    if not m:
        return []
    number = m.group(1)
    name = _fab_name(title)
    pitch = re.search(r"\((red|yellow|blue)\)", title, re.I)
    if not pitch:                                              # "Bonds Of Ancestry Yellow"
        pitch = re.search(r"\s(red|yellow|blue)$", name, re.I)
        name = name[:pitch.start()] if pitch else name
    whole = parse_text(title, _tag_value(tags, "Printing"))
    out: dict[str, RawListing] = {}
    for v in p.get("variants") or []:
        price = parse_money(v.get("price"))
        vt = v.get("title") or ""
        if not v.get("available") or not price or price <= 0 or _foreign(vt):
            continue
        sku = (v.get("sku") or "").upper()
        if re.match(r"FAB-(?!EN)[A-Z]{2}-", sku) or re.search(rf"{number}\S*-(?:JA|DE|FR|IT|ES)-", sku):
            continue
        said = parse_text(vt.replace("Holofoil", "Foil"))
        sku_finish, sku_edition = _fab_sku_words(sku)
        finish = _FAB_NAMES.get(said["finish"] or whole["finish"]) or sku_finish
        if not finish:
            finish = "Rainbow Foil" if re.search(r"\bfoil\b", f"{vt} {title}", re.I) else "Normal"
        edition = _FAB_EDITIONS.get(said["edition"] or whole["edition"]) or sku_edition
        art = {"marvel": "Marvel", "extendedart": "Extended Art", "fullart": "Full Art", "alt_art": "Alternate Art",
               "alt_border": "Alternate Border"}
        words = [art[t] for t in sorted(said["tags"] | whole["tags"]) if t in art]
        if re.search(rf"{number}[_-]MV\b", sku) and "Marvel" not in words:
            words.append("Marvel")
        if re.search(rf"{number}-EXTENDED\b", sku) and "Extended Art" not in words:
            words.append("Extended Art")
        variant = ", ".join([*words, *([edition] if edition else [])])
        key = "|".join([finish.lower(), edition or "", *words]).replace(" ", "-").lower()
        shown = name + (f" ({pitch.group(1).title()})" if pitch else "")
        _add(out, store, p, key, finish, v, vt, price, RawListing(
            site_key="", raw_title=shown, raw_set=_tag_value(tags, "Set"), raw_set_code=number, raw_variant=variant or None,
            raw_collector_number=number, raw_finish=finish))
    return list(out.values())


def _fab_name(title: str) -> str:
    t = re.sub(r"\[[^\]]*\]", " ", title)
    t = re.sub(r"\([^()]*\)", "|", t)                      # what follows the first bracket is set, rarity, finish
    t = t.strip(" |-").split("|")[0]
    t = _FAB_ID.sub("|", t).split("|")[0] if _FAB_ID.search(t) and not _FAB_ID.match(t.strip()) else t
    t = re.split(r"\s+-\s+", t)[0]
    t = re.sub(r"\b(?:marvel|extended art|full art|rainbow foil|cold foil|1st edition|unlimited)\b", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -")


# ---- shared ---------------------------------------------------------------------------------------------------

def _add(out: dict, store: Store, p: dict, key: str, finish: str, v: dict, vt: str, price: float,
         listing: RawListing) -> None:
    """Add one variant's price to its listing. Several variants in one condition: keep the cheapest."""
    cond = condition(vt)
    if not cond and vt.lower() in ("default title", "") and any("near mint" in t.lower() for t in _tags(p)):
        cond = "NM"
    if not cond:
        cond = condition(p.get("title") or "") if re.search(r"near mint|played", p.get("title") or "", re.I) else None
    cond = cond or store.default_condition
    item = out.get(key)
    if not item:
        listing.site_key = f"shopify:{p['id']}|{key}"
        listing.site_product_id = str(p["id"])
        listing.url = f"{store.url}/products/{p.get('handle')}"
        item = out[key] = listing
    for seen in item.prices:
        if seen.condition == cond:
            seen.price = min(seen.price, price)
            return
    item.prices.append(Price("sell", price, None, condition=cond))   # stock count is not published: None = in stock


def parse(store: Store, game: str, product: dict) -> list[RawListing]:
    return parse_mtg(store, product) if game == "mtg" else parse_fab(store, product)
