"""Polymarket authentication handler.

This module provides authentication utilities for Polymarket CLOB API.
The py-clob-client library handles the actual signing and credential derivation.
"""

from dataclasses import dataclass

import structlog


logger = structlog.get_logger(__name__)


@dataclass
class ApiCredentials:
    """Polymarket API credentials.
    
    Compatible wrapper around py-clob-client's ApiCreds.
    """
    api_key: str
    api_secret: str
    api_passphrase: str
    
    @classmethod
    def from_clob_creds(cls, creds) -> "ApiCredentials":
        """Create from py-clob-client ApiCreds object."""
        return cls(
            api_key=creds.api_key,
            api_secret=creds.api_secret,
            api_passphrase=creds.api_passphrase,
        )


# Polygon chain ID for mainnet
POLYGON_CHAIN_ID = 137

# Signature types
SIGNATURE_TYPE_EOA = 0      # Externally Owned Account
SIGNATURE_TYPE_POLY = 1     # Polymarket Proxy Wallet
SIGNATURE_TYPE_GNOSIS = 2   # Gnosis Safe
