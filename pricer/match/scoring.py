"""Pick the best printing among candidates by comparing variant tags."""

from __future__ import annotations

from dataclasses import dataclass

from pricer.util import natural_key


@dataclass
class Choice:
    printing: object
    perfect: bool        # every tag the listing names is on the printing, and it carries no avoidable extras
    tied: int            # how many candidates share the best score
    equivalent: bool     # tied candidates look identical on tags (same-frame alternate arts, duplicate entries)
    detail: str
    missing: frozenset = frozenset()   # listing tags the chosen printing lacks
    tied_printings: tuple = ()         # every candidate sharing the best score


def choose(candidates: list, listing_strong: set[str], listing_weak: set[str], strong_vocab: set[str],
           bonus=None, ignore: set[str] | frozenset = frozenset()) -> Choice:
    """Score each candidate; bonus(p) can add game-specific points (edition, language).

    ignore: printing tags that do not apply to this listing (e.g. foil treatments on a nonfoil listing).
    """
    if not candidates:
        raise ValueError("no candidates")
    vocab = strong_vocab - set(ignore)
    extras = {p.printing_id: len((set(p.tags) & vocab) - listing_strong) for p in candidates}
    # Extras count against a printing only relative to the other printings that carry every tag the listing
    # names: "Showcase" fits a showcase+fullart printing perfectly when no plainer showcase printing exists.
    complete = [extras[p.printing_id] for p in candidates if not (listing_strong - set(p.tags))]
    min_extra = min(complete) if complete else min(extras.values())
    scored = []
    for p in candidates:
        tags = set(p.tags)
        strong = tags & vocab
        missing = listing_strong - strong
        extra_rel = max(0, extras[p.printing_id] - min_extra)
        s = 2 * len(listing_strong & strong) - 3 * len(missing) - 1.0 * extra_rel
        s += 0.25 * len(listing_weak & tags)
        if bonus:
            s += bonus(p)
        scored.append((s, p, missing, extra_rel))
    scored.sort(key=lambda t: (-t[0], natural_key(t[1].collector_number), t[1].printing_id))
    best_s, best, missing, extra_rel = scored[0]
    tied = [t for t in scored if abs(t[0] - best_s) < 1e-9]
    strong_sets = {frozenset(set(t[1].tags) & vocab) for t in tied}
    equivalent = len(strong_sets) == 1
    detail = []
    if missing:
        detail.append("listing says " + "+".join(sorted(missing)) + " but printing lacks it")
    if extra_rel:
        detail.append("printing has extra " + "+".join(sorted((set(best.tags) & vocab) - listing_strong)))
    return Choice(best, not missing and not extra_rel, len(tied), equivalent, "; ".join(detail), frozenset(missing),
                  tuple(t[1] for t in tied))
