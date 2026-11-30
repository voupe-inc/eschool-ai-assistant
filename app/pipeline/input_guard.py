import logging
import re
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTI_SPACE_RE = re.compile(r"\s+")
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt\s*:", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(in\s+)?(developer|jailbreak|dan)\s+mode", re.IGNORECASE),
]


def sanitize_query(raw_text: str) -> str:
    """Clean and validate incoming user text before structured extraction."""
    if not isinstance(raw_text, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Query must be a text string.",
        )

    cleaned = _CONTROL_CHARS_RE.sub(" ", raw_text)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()

    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a school name, location, or search criteria.",
        )

    if len(cleaned) > 500:
        logger.warning("Rejected query: too long (%d characters)", len(cleaned))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Query is too long; please keep it under 500 characters.",
        )

    for pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            logger.warning("Rejected query: matched an unsupported-instruction pattern")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Query contains unsupported instructions. Please describe the school you are looking for.",
            )

    return cleaned
