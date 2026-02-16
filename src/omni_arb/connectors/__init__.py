"""Connectors package."""

from omni_arb.connectors.base import BaseConnector
from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.opinion import OpinionConnector

__all__ = [
    "BaseConnector",
    "PolymarketConnector",
    "OpinionConnector",
]
