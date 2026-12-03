"""Platform-wide AI provider mode, set by the Super Admin. Embeddings are not affected."""
from __future__ import annotations

import logging
from typing import Literal, get_args

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.exceptions import AIDisabledByPlatformError
from app.db.models.platform_ai_control import PlatformAiControl

logger = logging.getLogger("opsmind.ai.control")

AiMode = Literal["default", "groq_first", "gemini_first", "groq_only", "gemini_only", "all_off"]
AI_MODES: frozenset[str] = frozenset(get_args(AiMode))


def require_ai_mode(db: Session) -> AiMode:
    """The current mode, read fresh for every AI step. Raises when AI is off or the mode is unreadable."""
    try:
        # Savepoint: a failed read must leave the transaction usable to record the failed step.
        with db.begin_nested():
            mode = db.scalar(select(PlatformAiControl.mode))
    except SQLAlchemyError as exc:
        logger.error("Platform AI control is unreadable: %s", type(exc).__name__)
        mode = None
    if mode not in AI_MODES:
        raise AIDisabledByPlatformError(
            "The platform AI setting could not be read, so the AI call was not made."
        )
    if mode == "all_off":
        raise AIDisabledByPlatformError("AI is turned off by the platform administrator.")
    return mode
