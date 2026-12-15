"""Compatibility facade for ETF disclosure evidence helpers.

Reusable archive replay and suspension recognition live in
``src.market_facts.etf_adjusted.corporate_actions.evidence``. Watchlist-specific
window/ledger helpers live in ``src.research.etf_watchlist_archive``.
"""
from __future__ import annotations

from src.market_facts.etf_adjusted.corporate_actions.evidence import (
    DisclosureArchive,
    suspension_fact,
    suspension_status,
)
from src.market_facts.etf_adjusted.io import checked_archive
from src.research.etf_watchlist_archive import (
    disclosure_window,
    require_ledger_match,
)

__all__ = [
    "DisclosureArchive",
    "checked_archive",
    "disclosure_window",
    "require_ledger_match",
    "suspension_fact",
    "suspension_status",
]
