import logging

import httpx

from app.adapters.eschool_client import EschoolClient
from app.pipeline.grounding import ground_results
from app.pipeline.input_guard import sanitize_query
from app.pipeline.interpreter import interpret_query, is_greeting_only
from app.pipeline.presenter import format_grounded_reply
from app.schemas import ChatResponse, FollowUpOption, GroundingNote, SearchCriteria


logger = logging.getLogger(__name__)


def _greeting_response(session_id: str | None = None) -> ChatResponse:
    options = [
        FollowUpOption(label="Primary schools", value="primary schools", field="level"),
        FollowUpOption(label="Secondary schools", value="secondary schools", field="level"),
        FollowUpOption(
            label="Set a fee budget (UGX)",
            value="school fees below 720,000 UGX",
            field="max_fees_ugx",
        ),
    ]
    reply = (
        "Hi! I help parents search Ugandan schools on **eschool.ug** by level, term fee budget (UGX), "
        "location/district, day/boarding, and mixed/single-sex preference.\n\n"
        "Choose a starting option or tell me what you're looking for:"
    )
    return ChatResponse(
        reply=reply,
        criteria=SearchCriteria(raw_query="greeting", suggested_options=options),
        schools=[],
        notes=[],
        session_id=session_id,
        suggested_options=options,
        pending_criteria=None,
    )


class SearchPipelineOrchestrator:
    """Executes Layers 1 -> 5 deterministically for a parent search request."""

    def __init__(self, client: EschoolClient) -> None:
        self._client = client

    async def run(
        self,
        raw_message: str,
        pending_criteria: SearchCriteria | None = None,
        search_now: bool = False,
        session_id: str | None = None,
    ) -> ChatResponse:
        # Layer 1: Input Guard
        clean_query = sanitize_query(raw_message)

        # Tier 0: Contained greeting response
        if not pending_criteria and is_greeting_only(clean_query):
            logger.info("Greeting detected; skipping search")
            return _greeting_response(session_id=session_id)

        # Layer 2: Structured Criteria Extraction
        criteria = await interpret_query(
            clean_query,
            pending=pending_criteria,
            search_now=search_now,
        )

        logger.info(
            "Criteria: level=%s area=%s max_fees=%s budget_mode=%s turn=%s",
            criteria.level,
            criteria.district_or_area,
            criteria.max_fees_ugx,
            criteria.budget_mode.value,
            criteria.turn_count,
        )

        # Bounded follow-up gate when key slots are missing
        if criteria.clarification_needed and not search_now:
            logger.info("Asking a clarifying question before searching")
            option_lines = "\n".join(f"- **{opt.label}**" for opt in criteria.suggested_options)
            reply = (
                f"{criteria.clarification_needed}\n\n{option_lines}"
                if option_lines
                else criteria.clarification_needed
            )
            return ChatResponse(
                reply=reply,
                criteria=criteria,
                schools=[],
                notes=[
                    GroundingNote(
                        code="CLARIFICATION_NEEDED",
                        message="Waiting for bounded slot selection before querying directory.",
                    )
                ],
                session_id=session_id,
                suggested_options=criteria.suggested_options,
                pending_criteria=criteria,
            )

        # Layer 3: eschool.ug Search & Detail Adapter
        try:
            total_reported, schools, actual_url = await self._client.search_schools(criteria)
        except httpx.HTTPError as exc:
            logger.warning("Search against eschool.ug failed (%s)", exc.__class__.__name__)
            error_note = GroundingNote(
                code="UPSTREAM_UNAVAILABLE",
                message=(
                    f"Could not complete search against eschool.ug ({exc.__class__.__name__}). "
                    "Please try again shortly or check eschool.ug/find-schools/search directly."
                ),
            )
            return ChatResponse(
                reply=(
                    "I ran into a network or response issue while connecting to **eschool.ug**, "
                    "so I can't verify live school listings right now."
                ),
                criteria=criteria,
                schools=[],
                notes=[error_note],
                session_id=session_id,
                suggested_options=[],
                pending_criteria=None,
            )

        # Layer 4: Deterministic Grounding & Verification
        grounded = ground_results(
            criteria=criteria,
            total_reported_by_site=total_reported,
            schools=schools,
            search_url=actual_url,
        )

        # Layer 5: Parent-Friendly Grounded Presentation
        logger.info(
            "Grounded %d school(s); notes=%s",
            len(grounded.schools),
            [n.code for n in grounded.notes],
        )
        reply = format_grounded_reply(grounded)

        return ChatResponse(
            reply=reply,
            criteria=grounded.criteria,
            schools=grounded.schools,
            notes=grounded.notes,
            session_id=session_id,
            suggested_options=[],
            pending_criteria=None,
        )
