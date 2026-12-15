"""Publishing ownership and contract metadata for ETF adjusted assets.

Data Publishing (immutable data asset versions and the formal ``latest``
pointer) is owned by ``src.market_facts.etf_adjusted``. Product Publishing
(research reports, dashboards, HPR/Risk Profile products and Daily Observation)
is owned by the consuming research/observation layers and must bind to a pinned
accepted data asset without mutating it. The transitional watchlist daily
publisher remains in ``src.research.etf_watchlist_daily`` until its data
publishing portion is migrated here; see docs/ETF_ADJUSTED_PUBLISHING_CONTRACT.md.
"""
from __future__ import annotations

DATA_ASSET_OWNER = "src.market_facts.etf_adjusted"
DATA_PUBLISHING_OWNER = "src.market_facts.etf_adjusted.publishing"
PRODUCT_PUBLISHING_OWNER = "src.observation / src.research (consumers)"
PUBLISHING_CONTRACT_VERSION = "1.0"
TRANSITIONAL_WATCHLIST_PUBLISHER = "src.research.etf_watchlist_daily"
DATA_ASSET_DATASET = "etf_watchlist_adjusted_price"
DATA_ASSET_PRICE_BASIS = "adjusted_etf_close"
DATA_ASSET_ADJUSTMENT_METHOD = "qfq"


__all__ = [
    "DATA_ASSET_ADJUSTMENT_METHOD",
    "DATA_ASSET_DATASET",
    "DATA_ASSET_OWNER",
    "DATA_ASSET_PRICE_BASIS",
    "DATA_PUBLISHING_OWNER",
    "PRODUCT_PUBLISHING_OWNER",
    "PUBLISHING_CONTRACT_VERSION",
    "TRANSITIONAL_WATCHLIST_PUBLISHER",
]
