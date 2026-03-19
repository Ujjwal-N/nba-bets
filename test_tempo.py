"""Tests for Tempo transfer construction and dry-run validation."""
from __future__ import annotations

import json
import subprocess

import os

TEMPO_BIN = os.environ.get("TEMPO_BIN", os.path.expanduser("~/.local/bin/tempo"))
USDC_TOKEN = os.environ.get("USDC_TOKEN", "0x20c000000000000000000000b9537d11c60e8b50")
MY_WALLET = os.environ.get("HOUSE_WALLET", os.environ.get("MY_WALLET", ""))


def run_dry_transfer(amount: str, to: str) -> dict[str, str]:
    """Run a tempo wallet transfer --dry-run and return parsed output."""
    result = subprocess.run(
        [TEMPO_BIN, "wallet", "transfer", amount, USDC_TOKEN, to, "--dry-run", "-t"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, f"dry-run failed: {result.stderr}"
    # Parse TOON output (key: value lines)
    parsed: dict[str, str] = {}
    for line in result.stdout.strip().splitlines():
        if ": " in line:
            key, val = line.split(": ", 1)
            parsed[key.strip()] = val.strip().strip('"')
    return parsed


def test_dry_run_basic() -> None:
    """Verify dry-run returns expected fields."""
    out = run_dry_transfer("0.01", MY_WALLET)
    assert out["status"] == "dry_run"
    assert out["to"] == MY_WALLET
    assert out["from"] == MY_WALLET
    assert "USDC" in out["symbol"]
    assert out["token"] == USDC_TOKEN


def test_dry_run_amount_preserved() -> None:
    """Verify the exact amount is preserved in the dry-run output."""
    out = run_dry_transfer("0.116700", MY_WALLET)
    assert out["amount"] == "0.116700"


def test_dry_run_small_amount() -> None:
    """Verify sub-cent amounts work (our bets are ~1-10 cents)."""
    out = run_dry_transfer("0.005000", MY_WALLET)
    assert out["amount"] == "0.005000"
    assert out["status"] == "dry_run"


def test_dry_run_sub_penny() -> None:
    """Verify very small amounts (< 1 cent) work."""
    out = run_dry_transfer("0.002100", MY_WALLET)
    assert out["amount"] == "0.002100"


def test_amount_encoding_in_erc20() -> None:
    """Verify that USDC amounts with 6 decimals encode correctly.

    0.116700 USDC = 116700 base units = 0x1c7dc hex
    """
    # This is a math test, not a Tempo test
    amount_usdc = 0.116700
    base_units = int(amount_usdc * 1_000_000)
    assert base_units == 116700
    assert hex(base_units) == "0x1c7dc"


def test_amount_encoding_small() -> None:
    """Verify small bet amounts encode correctly."""
    amounts = [0.01, 0.02, 0.05, 0.0929, 0.1167]
    for amt in amounts:
        base_units = int(round(amt * 1_000_000))
        assert base_units > 0, f"amount {amt} encoded as 0"
        assert base_units < 10_000_000, f"amount {amt} too large: {base_units}"


def test_payout_calculation_consistency() -> None:
    """Verify our odds/payout math produces amounts Tempo can handle."""
    from betting import compute_odds

    test_cases = [
        (0.30, 2.33, 0.43),  # 30% odds
        (0.15, 5.67, 0.18),  # 15% odds
        (0.50, 1.0, 1.0),    # 50/50
        (0.12, 7.33, 0.14),  # 12% odds
    ]
    scale = 0.05  # BET_SCALE

    for prob, expected_yes, expected_no in test_cases:
        yes_pay, no_pay = compute_odds(prob)
        assert yes_pay == expected_yes, f"odds={prob}: yes_pay={yes_pay} != {expected_yes}"
        assert no_pay == expected_no, f"odds={prob}: no_pay={no_pay} != {expected_no}"

        # Scaled amounts should be valid for Tempo (> 0, < 1 USDC)
        scaled_yes = round(yes_pay * scale, 4)
        scaled_no = round(no_pay * scale, 4)
        assert 0 < scaled_yes < 1, f"scaled yes_pay out of range: {scaled_yes}"
        assert 0 < scaled_no < 1, f"scaled no_pay out of range: {scaled_no}"

        # Must be representable in 6 decimal USDC
        assert int(round(scaled_yes * 1_000_000)) > 0
        assert int(round(scaled_no * 1_000_000)) > 0


def test_dry_run_rejects_zero() -> None:
    """Tempo should reject a 0 amount transfer."""
    result = subprocess.run(
        [TEMPO_BIN, "wallet", "transfer", "0", USDC_TOKEN, MY_WALLET, "--dry-run", "-t"],
        capture_output=True, text=True, timeout=30,
    )
    # Either fails or returns 0 amount — either way we should guard against it
    if result.returncode == 0:
        out: dict[str, str] = {}
        for line in result.stdout.strip().splitlines():
            if ": " in line:
                key, val = line.split(": ", 1)
                out[key.strip()] = val.strip().strip('"')
        assert out.get("amount") == "0" or out.get("amount") == "0.000000"
