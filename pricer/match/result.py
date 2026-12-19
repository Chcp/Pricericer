from __future__ import annotations

from dataclasses import dataclass

MATCHED_AT = 0.8  # confidence at or above this counts as matched; below goes to the review queue


@dataclass
class MatchResult:
    printing_id: str | None
    finish: str | None
    method: str | None
    confidence: float
    reason: str = ""
    candidates: int = 0

    @property
    def status(self) -> str:
        if not self.printing_id:
            return "unmatched"
        return "matched" if self.confidence >= MATCHED_AT else "review"

    @property
    def sku_id(self) -> str | None:
        if not self.printing_id:
            return None
        if self.printing_id.startswith("fab:"):
            return self.printing_id
        return f"{self.printing_id}:{self.finish}"


def unmatched(reason: str, candidates: int = 0) -> MatchResult:
    return MatchResult(None, None, None, 0.0, reason, candidates)
