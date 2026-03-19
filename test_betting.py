"""Tests for core betting mechanics."""
from betting import Bet, Wallet, compute_odds, resolve_bet


def test_compute_odds_30_percent() -> None:
    yes_pay, no_pay = compute_odds(0.30)
    assert yes_pay == 2.33  # unlikely side pays more
    assert no_pay == 0.43   # likely side pays less


def test_compute_odds_50_percent() -> None:
    yes_pay, no_pay = compute_odds(0.50)
    assert yes_pay == 1.0
    assert no_pay == 1.0


def test_compute_odds_low_probability() -> None:
    yes_pay, no_pay = compute_odds(0.12)
    assert yes_pay == 7.33
    assert no_pay == 0.14


def test_compute_odds_capped() -> None:
    yes_pay, no_pay = compute_odds(0.05)
    assert yes_pay == 10.0  # capped at 10
    assert no_pay == 0.05


def test_single_player_wins_yes() -> None:
    wallets = {"alice": Wallet("alice", 100.0)}
    bet = Bet("b1", "Steph scores?", answer="Yes", yes_payout=2.33, no_payout=0.43, picks={"alice": "Yes"})
    results = resolve_bet(bet, wallets)
    assert results["alice"] == 2.33
    assert wallets["alice"].balance == 102.33


def test_single_player_loses_yes() -> None:
    wallets = {"alice": Wallet("alice", 100.0)}
    bet = Bet("b1", "Steph scores?", answer="No", yes_payout=2.33, no_payout=0.43, picks={"alice": "Yes"})
    results = resolve_bet(bet, wallets)
    assert results["alice"] == -2.33
    assert wallets["alice"].balance == 97.67


def test_single_player_wins_no() -> None:
    wallets = {"alice": Wallet("alice", 100.0)}
    bet = Bet("b1", "Steph scores?", answer="No", yes_payout=2.33, no_payout=0.43, picks={"alice": "No"})
    results = resolve_bet(bet, wallets)
    assert results["alice"] == 0.43
    assert wallets["alice"].balance == 100.43


def test_single_player_loses_no() -> None:
    wallets = {"alice": Wallet("alice", 100.0)}
    bet = Bet("b1", "Steph scores?", answer="Yes", yes_payout=2.33, no_payout=0.43, picks={"alice": "No"})
    results = resolve_bet(bet, wallets)
    assert results["alice"] == -0.43
    assert wallets["alice"].balance == 99.57


def test_two_players_opposite_sides() -> None:
    wallets = {"alice": Wallet("alice", 100.0), "bob": Wallet("bob", 100.0)}
    bet = Bet("b1", "3-pointer?", answer="Yes", yes_payout=2.33, no_payout=0.43, picks={"alice": "Yes", "bob": "No"})
    results = resolve_bet(bet, wallets)
    assert results["alice"] == 2.33   # alice wins
    assert results["bob"] == -0.43    # bob loses what he risked (no side payout)
    assert wallets["alice"].balance == 102.33
    assert wallets["bob"].balance == 99.57


def test_two_players_same_side_both_win() -> None:
    wallets = {"alice": Wallet("alice", 100.0), "bob": Wallet("bob", 100.0)}
    bet = Bet("b1", "3-pointer?", answer="Yes", yes_payout=2.33, no_payout=0.43, picks={"alice": "Yes", "bob": "Yes"})
    results = resolve_bet(bet, wallets)
    assert results["alice"] == 2.33
    assert results["bob"] == 2.33


def test_no_picks_no_changes() -> None:
    wallets = {"alice": Wallet("alice", 100.0)}
    bet = Bet("b1", "3-pointer?", answer="Yes", yes_payout=2.33, no_payout=0.43, picks={})
    results = resolve_bet(bet, wallets)
    assert results == {}
    assert wallets["alice"].balance == 100.0


def test_result_always_has_entry_for_picker() -> None:
    """The bug: player_results was empty when only 1 player bet, showing LOST $0."""
    wallets = {"ujjwal": Wallet("ujjwal", 100.0)}
    bet = Bet("b1", "LeBron answer back?", answer="Yes", yes_payout=1.86, no_payout=0.54, picks={"ujjwal": "No"})
    results = resolve_bet(bet, wallets)
    # Ujjwal picked No, answer is Yes, so he loses his No-side risk
    assert results["ujjwal"] == -0.54
    assert wallets["ujjwal"].balance == 99.46
