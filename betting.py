"""Core betting mechanics — extracted for testability."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Wallet:
    name: str
    balance: float = 100.0


@dataclass
class Bet:
    bet_id: str
    prompt: str
    answer: str  # correct answer: "Yes" or "No"
    yes_payout: float  # what you win/risk betting Yes
    no_payout: float  # what you win/risk betting No
    picks: dict[str, str] = field(default_factory=dict)  # player_name -> "Yes"/"No"

    def payout_for_side(self, side: str) -> float:
        return self.yes_payout if side == "Yes" else self.no_payout

    def risk_for_side(self, side: str) -> float:
        """What you lose if wrong — same as what you'd win."""
        return self.payout_for_side(side)


def compute_odds(probability: float) -> tuple[float, float]:
    """Given P(Yes), return (yes_payout, no_payout) per $1 base.

    Each side's payout = risk = the amount shown on the button.
    Yes payout = (1 - p) / p  (capped at 10)
    No payout  = p / (1 - p)  (capped at 5)
    """
    yes_payout = round(min((1 - probability) / probability, 10.0), 2)
    no_payout = round(min(probability / (1 - probability), 5.0), 2)
    return yes_payout, no_payout


def resolve_bet(bet: Bet, wallets: dict[str, Wallet]) -> dict[str, float]:
    """Resolve a bet: winners gain their side's payout, losers lose their side's payout.

    Returns a dict of player_name -> balance change (positive = won, negative = lost).
    Single-player bets still pay out (against the house).
    """
    results: dict[str, float] = {}

    for player_name, pick in bet.picks.items():
        payout = bet.payout_for_side(pick)
        if pick == bet.answer:
            # Won
            wallets[player_name].balance += payout
            results[player_name] = payout
        else:
            # Lost
            wallets[player_name].balance -= payout
            results[player_name] = -payout

    return results
