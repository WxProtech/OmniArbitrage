"""Cross-exchange event mapping models.

Defines the mapping between the same event on different prediction market
platforms (e.g. Polymarket and Opinion).
"""

from dataclasses import dataclass, field
from typing import Dict


@dataclass
class EventMapping:
    """
    A mapping that links the same event across two exchanges.
    
    Since the same event may have different names on Polymarket and Opinion,
    this mapping allows manual (or auto-confirmed) pairing.
    """
    mapping_id: str                          # Unique ID (uuid4)
    event_name: str                          # User-defined friendly name
    
    # Polymarket side
    polymarket_condition_id: str             # Polymarket condition ID (market_id)
    
    # Opinion side
    opinion_market_id: str                   # Opinion market ID (numeric, stored as str)
    
    # Fields with defaults
    polymarket_slug: str = ""                # Optional slug for readability
    
    # Outcome mapping: polymarket_outcome_name -> opinion_outcome_name
    # e.g. {"Yes": "Yes", "No": "No"}
    outcome_mapping: Dict[str, str] = field(default_factory=dict)
    
    # Metadata
    created_at: str = ""                     # ISO format timestamp
    active: bool = True
    notes: str = ""                          # Optional user notes
    
    def to_dict(self) -> dict:
        """Serialize to dict for JSON persistence."""
        return {
            "mapping_id": self.mapping_id,
            "event_name": self.event_name,
            "polymarket_condition_id": self.polymarket_condition_id,
            "polymarket_slug": self.polymarket_slug,
            "opinion_market_id": self.opinion_market_id,
            "outcome_mapping": self.outcome_mapping,
            "created_at": self.created_at,
            "active": self.active,
            "notes": self.notes,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "EventMapping":
        """Deserialize from dict."""
        return cls(
            mapping_id=data["mapping_id"],
            event_name=data["event_name"],
            polymarket_condition_id=data["polymarket_condition_id"],
            polymarket_slug=data.get("polymarket_slug", ""),
            opinion_market_id=data["opinion_market_id"],
            outcome_mapping=data.get("outcome_mapping", {}),
            created_at=data.get("created_at", ""),
            active=data.get("active", True),
            notes=data.get("notes", ""),
        )
