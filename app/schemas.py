from enum import Enum
from pydantic import BaseModel, Field


class BudgetMode(str, Enum):
    NONE = "none"
    STRICT_MAX = "strict_max"
    FLEXIBLE = "flexible"


class FollowUpOption(BaseModel):
    label: str
    value: str
    field: str


class SearchCriteria(BaseModel):
    raw_query: str = ""
    keyword: str = ""
    district_or_area: str | None = None
    county_or_division: str | None = None
    min_fees_ugx: int | None = None
    max_fees_ugx: int | None = None
    budget_mode: BudgetMode = BudgetMode.NONE
    boarding_type: str = "any"  # any | day | boarding | day_and_boarding
    gender: str = "any"  # any | mixed | boys | girls
    level: str = "any"  # any | nursery | primary | secondary
    admission_class: str | None = None
    religion: str | None = None
    clarification_needed: str | None = None
    suggested_options: list[FollowUpOption] = Field(default_factory=list)
    turn_count: int = 0


class FeeItem(BaseModel):
    category: str
    class_range: str | None = None
    amount_ugx: int | None = None
    frequency: str | None = None
    raw_text: str = ""


class SchoolRecord(BaseModel):
    name: str
    slug: str | None = None
    detail_url: str | None = None
    location: str | None = None
    district: str | None = None
    level: str | None = None
    gender: str | None = None
    religion: str | None = None
    boarding_type: str | None = None
    summary_fee_text: str | None = None
    fees_unpublished: bool = False
    min_tuition_ugx: int | None = None
    max_tuition_ugx: int | None = None
    fee_breakdown: list[FeeItem] = Field(default_factory=list)
    phone_numbers: list[str] = Field(default_factory=list)
    email_obfuscated: bool = False
    verified_source_url: str | None = None
    match_reasons: list[str] = Field(default_factory=list)


class GroundingNote(BaseModel):
    code: str
    message: str


class GroundedSearchResult(BaseModel):
    criteria: SearchCriteria
    schools: list[SchoolRecord] = Field(default_factory=list)
    total_reported_by_site: int = 0
    search_url: str = ""
    notes: list[GroundingNote] = Field(default_factory=list)


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    pending_criteria: SearchCriteria | None = None
    search_now: bool = False


class ChatResponse(BaseModel):
    reply: str
    criteria: SearchCriteria
    schools: list[SchoolRecord] = Field(default_factory=list)
    notes: list[GroundingNote] = Field(default_factory=list)
    session_id: str | None = None
    suggested_options: list[FollowUpOption] = Field(default_factory=list)
    pending_criteria: SearchCriteria | None = None
