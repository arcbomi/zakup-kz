"""EurasianTech-Tender (eurasiantech-tender.kz) platform package."""

from platforms.eurasiantech.client import (
    ALMATY,
    HEADERS,
    ORIGIN,
    TABS,
    brief_purchase,
    fetch_html,
    find_lots,
    open_purchases,
    parse_almaty_dt,
    parse_amount,
    parse_listing_html,
    resolve_purchase,
    search_url,
    tracked_eurasiantech,
)

__all__ = [
    "ALMATY",
    "HEADERS",
    "ORIGIN",
    "TABS",
    "brief_purchase",
    "fetch_html",
    "find_lots",
    "open_purchases",
    "parse_almaty_dt",
    "parse_amount",
    "parse_listing_html",
    "resolve_purchase",
    "search_url",
    "tracked_eurasiantech",
]
