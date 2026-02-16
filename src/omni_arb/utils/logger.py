"""Logging utilities."""

import logging
import sys
from typing import Optional

import structlog


def _callsite_formatter(logger, method_name, event_dict):
    """
    Compact callsite info into a readable prefix like [client.py:100:initialize].
    Removes the individual filename/lineno/func_name keys.
    """
    filename = event_dict.pop("filename", "")
    lineno = event_dict.pop("lineno", "")
    func_name = event_dict.pop("func_name", "")
    if filename:
        event_dict["loc"] = f"{filename}:{lineno}:{func_name}"
    return event_dict


def setup_logging(level: str = "INFO") -> None:
    """
    Setup structured logging with structlog.
    
    Args:
        level: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
    """
    # Configure standard logging
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, level.upper(), logging.INFO),
    )
    
    # Configure structlog
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.processors.CallsiteParameterAdder(
                [
                    structlog.processors.CallsiteParameter.FILENAME,
                    structlog.processors.CallsiteParameter.LINENO,
                    structlog.processors.CallsiteParameter.FUNC_NAME,
                ],
            ),
            _callsite_formatter,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.dev.ConsoleRenderer(colors=True),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: Optional[str] = None) -> structlog.BoundLogger:
    """
    Get a logger instance.
    
    Args:
        name: Logger name, typically __name__ of the calling module.
        
    Returns:
        A configured structlog logger.
    """
    return structlog.get_logger(name)

