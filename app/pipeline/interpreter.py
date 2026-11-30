import logging
import re
from openai import AsyncOpenAI

from app.config import settings
from app.schemas import BudgetMode, FollowUpOption, SearchCriteria

logger = logging.getLogger(__name__)

_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening)|yo|sup|thanks?|thank\s+you)[!.?\s]*$",
    re.IGNORECASE,
)

_FEE_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:ugx|ush|shs|ugandan\s+shillings?)?\s*"
    r"(\d+(?:[.,]\d+)?)\s*"
    r"(k|thousand|m|mil|million)?(?:\s*(?:ugx|ush|shs|ugandan\s+shillings?))?(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

_BUDGET_PHRASE_RE = re.compile(
    r"\b(?:under|below|less\s+than|up\s+to|max(?:imum)?|at\s+most|min(?:imum)?|above|over|around|about|budget|fees?)\b"
    r"(?:\s+(?:of|is|at))?\s*(?:ugx|ush|shs|ugandan\s+shillings?)?\s*"
    r"\d+(?:[.,]\d+)?\s*(?:k|thousand|m|mil|million)?(?:\s*(?:ugx|ush|shs|ugandan\s+shillings?))?\b",
    re.IGNORECASE,
)

_FILLER_WORDS_RE = re.compile(
    r"\b(?:i\s+want|i\s+need|looking\s+for|find|show|list|give|me|a|an|the|for|in|at|with|"
    r"schools?|high\s+schools?|senior|day|boarding|mixed|boys?|girls?|only|please|ugandan|shillings?|"
    r"ugx|ush|shs|fees?|fee|under|below|above|over|less|than|max(?:imum)?|min(?:imum)?|up\s+to|budget|"
    r"admitting|currently|preferably|around|division|county)\b",
    re.IGNORECASE,
)

_ADMISSION_CLASS_RE = re.compile(r"\b(?:senior\s+one|s\.?\s*1|p\.?\s*1|s[1-6]|p[1-7])\b", re.IGNORECASE)

_KNOWN_DIVISIONS = (
    "kampala central division",
    "central division",
    "nakawa division",
    "makindye division",
    "kawempe division",
    "rubaga division",
    "lubaga division",
)

_KNOWN_LOCATIONS = (
    "kampala",
    "wakiso",
    "mukono",
    "jinja",
    "mbarara",
    "entebbe",
    "gulu",
    "masaka",
    "luweero",
    "mityana",
    "wobulenzi",
    "kisugu",
    "bugolobi",
    "kabalagala",
    "kololo",
    "namungoona",
    "gayaza",
    "nsangi",
    "kalisizo",
    "matale",
    "kabarole",
)

_SHARED_LLM_CLIENT: AsyncOpenAI | None = None
_SHARED_LLM_KEY: str | None = None
_SHARED_LLM_BASE_URL: str | None = None


def _get_llm_client() -> AsyncOpenAI | None:
    global _SHARED_LLM_CLIENT, _SHARED_LLM_KEY, _SHARED_LLM_BASE_URL
    if not settings.llm_api_key:
        return None
    if (
        _SHARED_LLM_CLIENT is None
        or _SHARED_LLM_KEY != settings.llm_api_key
        or _SHARED_LLM_BASE_URL != settings.llm_base_url
    ):
        kwargs: dict[str, str] = {"api_key": settings.llm_api_key}
        if settings.llm_base_url:
            kwargs["base_url"] = settings.llm_base_url
        _SHARED_LLM_CLIENT = AsyncOpenAI(**kwargs)
        _SHARED_LLM_KEY = settings.llm_api_key
        _SHARED_LLM_BASE_URL = settings.llm_base_url
    return _SHARED_LLM_CLIENT


def is_greeting_only(query: str) -> bool:
    return bool(_GREETING_RE.match(query.strip()))


def _parse_ugx_amount(raw_number: str, suffix: str | None) -> int:
    cleaned = raw_number.replace(",", "")
    value = float(cleaned)
    if suffix:
        s = suffix.lower()
        if s in {"k", "thousand"}:
            value *= 1_000
        elif s in {"m", "mil", "million"}:
            value *= 1_000_000
    elif value < 10_000:
        value *= 1_000
    return int(round(value))


def _extract_clean_keyword(query: str, district: str | None, division: str | None) -> str:
    text = _BUDGET_PHRASE_RE.sub(" ", query)
    text = _ADMISSION_CLASS_RE.sub(" ", text)
    text = _FILLER_WORDS_RE.sub(" ", text)
    text = re.sub(r"\b(?:primary|secondary|nursery|one|two|three|four|five|six|seven)\b", " ", text, flags=re.IGNORECASE)
    for place in (district, division):
        if place:
            text = re.sub(rf"\b{re.escape(place)}\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d+(?:[.,]\d+)?\b", " ", text)
    text = re.sub(r"[^\w\s'-]", " ", text)
    return " ".join(text.split()).strip()


def _extract_location(lower_query: str) -> str | None:
    for loc in _KNOWN_LOCATIONS:
        if re.search(rf"\b{re.escape(loc)}\b", lower_query):
            return loc.title()
    return None


def _extract_division(lower_query: str) -> str | None:
    for div in _KNOWN_DIVISIONS:
        if re.search(rf"\b{re.escape(div)}\b", lower_query):
            return div.title()
    return None


def _extract_admission_class(query: str) -> str | None:
    match = _ADMISSION_CLASS_RE.search(query)
    if not match:
        return None
    token = re.sub(r"\s+", "", match.group(0).upper())
    if token == "SENIORONE":
        return "S1"
    return token


def _build_bounded_follow_up(
    criteria: SearchCriteria,
    search_now: bool,
) -> tuple[str | None, list[FollowUpOption]]:
    """Ask a bounded follow-up only when neither level nor a specific keyword/location is set."""
    if search_now or criteria.turn_count >= 2:
        return None, []

    has_search_anchor = (
        criteria.level != "any"
        or bool(criteria.keyword.strip())
        or bool(criteria.district_or_area)
        or bool(criteria.county_or_division)
    )
    if has_search_anchor:
        return None, []

    options = [
        FollowUpOption(label="Primary school", value="primary", field="level"),
        FollowUpOption(label="Secondary school", value="secondary", field="level"),
        FollowUpOption(label="Nursery / Kindergarten", value="nursery", field="level"),
        FollowUpOption(label="Any level (search now)", value="any", field="level"),
    ]
    if criteria.max_fees_ugx is not None:
        question = (
            f"To find schools within UGX {criteria.max_fees_ugx:,}, which level should we target? "
            "Pick one option below:"
        )
    else:
        question = "Which school level are you looking for? Pick one option below:"
    return question, options


def _heuristic_interpret(
    query: str,
    pending: SearchCriteria | None = None,
    search_now: bool = False,
) -> SearchCriteria:
    lower = query.lower().strip()
    next_turn = (pending.turn_count + 1) if pending else 1

    min_fees_ugx: int | None = pending.min_fees_ugx if pending else None
    max_fees_ugx: int | None = pending.max_fees_ugx if pending else None
    budget_mode: BudgetMode = pending.budget_mode if pending else BudgetMode.NONE
    boarding_type: str = pending.boarding_type if pending else "any"
    gender: str = pending.gender if pending else "any"
    level: str = pending.level if pending else "any"
    district_or_area: str | None = pending.district_or_area if pending else None
    county_or_division: str | None = pending.county_or_division if pending else None
    admission_class: str | None = pending.admission_class if pending else None
    keyword: str = pending.keyword if pending else ""

    budget_triggers = (
        "under",
        "below",
        "less than",
        "max",
        "maximum",
        "at most",
        "up to",
        "min",
        "minimum",
        "above",
        "over",
        "budget",
        "fees",
        "around",
        "about",
        "shillings",
        "ugx",
    )
    if any(t in lower for t in budget_triggers):
        for match in _FEE_TOKEN_RE.finditer(query):
            num_str, suffix = match.groups()
            start_idx = match.start()
            if start_idx > 0 and query[start_idx - 1].lower() in {"s", "p"}:
                continue
            parsed = _parse_ugx_amount(num_str, suffix)
            if parsed >= 20_000:
                context_window = lower[max(0, start_idx - 25) : min(len(lower), match.end() + 20)]
                if any(k in context_window for k in ("min", "minimum", "above", "over", "at least")):
                    min_fees_ugx = parsed
                else:
                    max_fees_ugx = parsed
                    budget_mode = (
                        BudgetMode.FLEXIBLE
                        if ("around" in context_window or "about" in context_window)
                        else BudgetMode.STRICT_MAX
                    )

    if "day and boarding" in lower or "day & boarding" in lower:
        boarding_type = "day_and_boarding"
    elif "boarding" in lower:
        boarding_type = "boarding"
    elif re.search(r"\bday\b", lower):
        boarding_type = "day"

    if re.search(r"\bgirls?\b", lower):
        gender = "girls"
    elif re.search(r"\bboys?\b", lower):
        gender = "boys"
    elif re.search(r"\bmixed\b", lower):
        gender = "mixed"

    detected_class = _extract_admission_class(query)
    if detected_class:
        admission_class = detected_class
        if detected_class.startswith("S"):
            level = "secondary"
        elif detected_class.startswith("P"):
            level = "primary"

    if "nursery" in lower or "kindergarten" in lower:
        level = "nursery"
    elif "primary" in lower or re.search(r"\bp[1-7]\b", lower):
        level = "primary"
    elif "secondary" in lower or "high school" in lower or re.search(r"\bs[1-6]\b", lower):
        level = "secondary"

    detected_loc = _extract_location(lower)
    if detected_loc:
        district_or_area = detected_loc

    detected_div = _extract_division(lower)
    if detected_div:
        county_or_division = detected_div

    extracted_kw = _extract_clean_keyword(query, district_or_area, county_or_division)
    if extracted_kw:
        keyword = extracted_kw
    elif not keyword and level != "any":
        keyword = level

    criteria = SearchCriteria(
        raw_query=query,
        keyword=keyword,
        district_or_area=district_or_area,
        county_or_division=county_or_division,
        min_fees_ugx=min_fees_ugx,
        max_fees_ugx=max_fees_ugx,
        budget_mode=budget_mode,
        boarding_type=boarding_type,
        gender=gender,
        level=level,
        admission_class=admission_class,
        turn_count=next_turn,
    )

    clarification, options = _build_bounded_follow_up(criteria, search_now=search_now)
    criteria.clarification_needed = clarification
    criteria.suggested_options = options
    return criteria


async def interpret_query(
    query: str,
    pending: SearchCriteria | None = None,
    search_now: bool = False,
) -> SearchCriteria:
    """Layer 2: Deterministic first; consult LLM when configured and needed."""
    base = _heuristic_interpret(query, pending=pending, search_now=search_now)

    client = _get_llm_client()
    needs_llm_assist = client is not None and (
        (base.level == "any" and base.max_fees_ugx is None and not base.district_or_area)
        or (base.county_or_division is None and ("division" in query.lower() or "county" in query.lower()))
    )
    if not needs_llm_assist or client is None:
        logger.debug("LLM assist not needed or not configured; using rule-based criteria")
        return base

    logger.info("Rule-based criteria incomplete; asking LLM (%s) for structured extraction", settings.llm_model)

    system_prompt = (
        "You extract structured search filters for Uganda's eschool.ug directory. "
        "Convert shorthand amounts (e.g., 720k -> 720000, 1m or 1.2m -> 1200000) into integer UGX. "
        "Do not invent values that are not stated or implied. Return JSON matching SearchCriteria."
    )
    try:
        response = await client.beta.chat.completions.parse(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": query},
            ],
            response_format=SearchCriteria,
            temperature=0,
        )
        parsed = response.choices[0].message.parsed
        if parsed is not None:
            parsed.raw_query = query
            parsed.turn_count = base.turn_count
            if parsed.max_fees_ugx is not None and parsed.budget_mode == BudgetMode.NONE:
                parsed.budget_mode = BudgetMode.STRICT_MAX
            clarification, options = _build_bounded_follow_up(parsed, search_now=search_now)
            parsed.clarification_needed = clarification
            parsed.suggested_options = options
            logger.info("LLM extraction succeeded")
            return parsed
        logger.warning("LLM returned no parsed criteria; using rule-based criteria")
    except Exception as exc:
        logger.warning("LLM extraction failed (%s); using rule-based criteria", exc.__class__.__name__)
        logger.debug("LLM extraction error details", exc_info=True)

    return base
