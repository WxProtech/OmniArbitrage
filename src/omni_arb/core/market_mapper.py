"""Manual Market Mapper — CRUD + JSON persistence for event mappings.

Manages the mapping between the same event on Polymarket and Opinion.
Persists mappings to a JSON file for manual testing phase.
"""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import structlog

from omni_arb.models.event_mapping import EventMapping

logger = structlog.get_logger(__name__)

# Default mappings file location (project directory, not ~/.omni_arb which is for sensitive config)
DEFAULT_MAPPINGS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "data"
DEFAULT_MAPPINGS_FILE = DEFAULT_MAPPINGS_DIR / "event_mappings.json"


class ManualMarketMapper:
    """
    Manages cross-exchange event mappings with JSON file persistence.
    
    Usage:
        mapper = ManualMarketMapper()
        mapper.load()
        
        mapping = mapper.add(
            event_name="BTC $200k",
            polymarket_condition_id="0xabc...",
            opinion_market_id="123",
        )
        
        mapper.save()
    """
    
    def __init__(self, mappings_file: Optional[str] = None):
        """
        Initialize the mapper.
        
        Args:
            mappings_file: Path to JSON file. Defaults to ~/.omni_arb/event_mappings.json
        """
        self._file_path = Path(mappings_file) if mappings_file else DEFAULT_MAPPINGS_FILE
        self._mappings: Dict[str, EventMapping] = {}  # mapping_id -> EventMapping
    
    # ========== CRUD Operations ==========
    
    def add(
        self,
        event_name: str,
        polymarket_condition_id: str,
        opinion_market_id: str,
        polymarket_slug: str = "",
        outcome_mapping: Optional[Dict[str, str]] = None,
        notes: str = "",
    ) -> EventMapping:
        """
        Add a new event mapping.
        
        Args:
            event_name: Human-readable name (e.g. "BTC $200k by 2026")
            polymarket_condition_id: Polymarket condition ID or slug
            opinion_market_id: Opinion market ID (numeric string)
            polymarket_slug: Optional Polymarket slug for readability
            outcome_mapping: Outcome name mapping (polymarket -> opinion).
                             Defaults to {"Yes": "Yes", "No": "No"}.
            notes: Optional user notes
        
        Returns:
            The created EventMapping
        """
        if outcome_mapping is None:
            outcome_mapping = {"Yes": "Yes", "No": "No"}
        
        mapping = EventMapping(
            mapping_id=str(uuid.uuid4())[:8],
            event_name=event_name,
            polymarket_condition_id=polymarket_condition_id,
            polymarket_slug=polymarket_slug,
            opinion_market_id=opinion_market_id,
            outcome_mapping=outcome_mapping,
            created_at=datetime.now(timezone.utc).isoformat(),
            active=True,
            notes=notes,
        )
        
        self._mappings[mapping.mapping_id] = mapping
        self.save()
        
        logger.info(
            "Event mapping added",
            mapping_id=mapping.mapping_id,
            event_name=event_name,
            poly_id=polymarket_condition_id[:20] + "..." if len(polymarket_condition_id) > 20 else polymarket_condition_id,
            opinion_id=opinion_market_id,
        )
        
        return mapping
    
    def remove(self, mapping_id: str) -> bool:
        """
        Remove a mapping by ID.
        
        Returns:
            True if removed, False if not found.
        """
        if mapping_id in self._mappings:
            removed = self._mappings.pop(mapping_id)
            self.save()
            logger.info("Event mapping removed", mapping_id=mapping_id, event_name=removed.event_name)
            return True
        return False
    
    def get(self, mapping_id: str) -> Optional[EventMapping]:
        """Get a mapping by ID."""
        return self._mappings.get(mapping_id)
    
    def get_all(self, active_only: bool = True) -> List[EventMapping]:
        """
        Get all mappings.
        
        Args:
            active_only: If True, only return active mappings.
        """
        mappings = list(self._mappings.values())
        if active_only:
            mappings = [m for m in mappings if m.active]
        return mappings
    
    def set_active(self, mapping_id: str, active: bool) -> bool:
        """Enable/disable a mapping."""
        mapping = self._mappings.get(mapping_id)
        if mapping:
            mapping.active = active
            self.save()
            return True
        return False
    
    def update_outcome_mapping(
        self,
        mapping_id: str,
        outcome_mapping: Dict[str, str],
    ) -> bool:
        """Update the outcome mapping for an event."""
        mapping = self._mappings.get(mapping_id)
        if mapping:
            mapping.outcome_mapping = outcome_mapping
            self.save()
            return True
        return False
    
    # ========== Persistence ==========
    
    def save(self) -> None:
        """Save all mappings to JSON file."""
        self._file_path.parent.mkdir(parents=True, exist_ok=True)
        
        data = {
            "version": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "mappings": [m.to_dict() for m in self._mappings.values()],
        }
        
        with open(self._file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        
        logger.debug("Mappings saved", path=str(self._file_path), count=len(self._mappings))
    
    def load(self) -> int:
        """
        Load mappings from JSON file.
        
        Returns:
            Number of mappings loaded.
        """
        if not self._file_path.exists():
            logger.info("No mappings file found, starting fresh", path=str(self._file_path))
            return 0
        
        try:
            with open(self._file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            
            self._mappings.clear()
            for item in data.get("mappings", []):
                mapping = EventMapping.from_dict(item)
                self._mappings[mapping.mapping_id] = mapping
            
            logger.info(
                "Mappings loaded",
                path=str(self._file_path),
                count=len(self._mappings),
            )
            return len(self._mappings)
            
        except Exception as e:
            logger.error("Failed to load mappings", path=str(self._file_path), error=str(e))
            return 0
    
    @property
    def count(self) -> int:
        """Number of mappings."""
        return len(self._mappings)
    
    @property
    def file_path(self) -> Path:
        """Path to the mappings file."""
        return self._file_path
