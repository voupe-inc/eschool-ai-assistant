from app.schemas import (
    BudgetMode,
    GroundedSearchResult,
    GroundingNote,
    SchoolRecord,
    SearchCriteria,
)


def _matches_secondary_filters(school: SchoolRecord, criteria: SearchCriteria) -> bool:
    """Apply soft deterministic checks for gender, boarding/day, and level when known."""
    if criteria.gender != "any" and school.gender:
        g_val = school.gender.lower()
        if criteria.gender == "girls" and "girl" not in g_val and "mixed" not in g_val:
            return False
        if criteria.gender == "boys" and "boy" not in g_val and "mixed" not in g_val:
            return False
        if criteria.gender == "mixed" and "mixed" not in g_val:
            return False

    if criteria.boarding_type != "any" and school.boarding_type:
        b_val = school.boarding_type.lower()
        if criteria.boarding_type == "boarding" and "boarding" not in b_val:
            return False
        if criteria.boarding_type == "day" and "day" not in b_val:
            return False

    if criteria.level != "any" and school.level:
        l_val = school.level.lower()
        if criteria.level not in l_val:
            return False

    return True


def _build_match_reasons(school: SchoolRecord, criteria: SearchCriteria) -> list[str]:
    """Build factual match/verification statements strictly from known attributes."""
    reasons: list[str] = [f"Returned by eschool.ug search for '{criteria.raw_query}'"]

    if criteria.district_or_area:
        loc_text = (school.location or school.district or "").lower()
        if criteria.district_or_area.lower() in loc_text:
            reasons.append(f"Location matches {criteria.district_or_area}")
        else:
            reasons.append(f"Requested location '{criteria.district_or_area}' not confirmed on listing")

    if criteria.gender != "any":
        if school.gender:
            reasons.append(f"Gender listing: {school.gender}")
        else:
            reasons.append(f"Gender '{criteria.gender}' not verified on listing")

    if criteria.boarding_type != "any":
        if school.boarding_type:
            reasons.append(f"Section listing: {school.boarding_type}")
        else:
            reasons.append(f"Section '{criteria.boarding_type}' not verified on listing")

    if criteria.max_fees_ugx is not None:
        if school.fees_unpublished:
            reasons.append("Fees unpublished ('Contact School for Fees')")
        elif school.max_tuition_ugx is not None:
            if school.max_tuition_ugx <= criteria.max_fees_ugx:
                reasons.append(f"Max listed fee ({school.max_tuition_ugx:,} UGX) is within {criteria.max_fees_ugx:,} UGX")
            else:
                reasons.append(f"Listed fee reaches {school.max_tuition_ugx:,} UGX (above {criteria.max_fees_ugx:,} UGX cap)")

    if criteria.admission_class:
        reasons.append(f"Live admission status for '{criteria.admission_class}' not separately verified from search results")

    return reasons


def ground_results(
    criteria: SearchCriteria,
    total_reported_by_site: int,
    schools: list[SchoolRecord],
    search_url: str = "",
) -> GroundedSearchResult:
    """Verify retrieved school records and attach explicit accuracy/fee caveats."""
    notes: list[GroundingNote] = []

    filtered = [s for s in schools if _matches_secondary_filters(s, criteria)]
    for school in filtered:
        school.match_reasons = _build_match_reasons(school, criteria)

    if criteria.budget_mode == BudgetMode.STRICT_MAX and criteria.max_fees_ugx is not None:
        notes.append(
            GroundingNote(
                code="STRICT_FEE_FILTER_EXCLUDED_UNPRICED",
                message=(
                    f"Applied a max_fees filter of {criteria.max_fees_ugx:,} UGX; "
                    "listings without published fees ('Contact School for Fees') may be excluded or unverified."
                ),
            )
        )

    if criteria.admission_class:
        notes.append(
            GroundingNote(
                code="ADMISSION_CLASS_UNVERIFIED",
                message=(
                    f"Target admission class '{criteria.admission_class}' and live admission availability are not "
                    "guaranteed by search result metadata alone; confirm directly with the school."
                ),
            )
        )

    any_unpublished = any(s.fees_unpublished for s in filtered)
    if any_unpublished:
        notes.append(
            GroundingNote(
                code="FEES_UNPUBLISHED",
                message=(
                    "One or more matching schools list 'Contact School for Fees' rather than published tuition "
                    "figures; verify term fees directly with the school."
                ),
            )
        )

    mismatch_schools = [s.name for s in filtered if s.summary_fee_text and s.fee_breakdown]
    if mismatch_schools:
        notes.append(
            GroundingNote(
                code="FEE_TIER_MISMATCH_WITH_SUMMARY",
                message=(
                    f"{', '.join(mismatch_schools)} shows summary fee text alongside class/section fee rows; "
                    "confirm the exact class tier and day/boarding option."
                ),
            )
        )

    if not filtered:
        notes.append(
            GroundingNote(
                code="ZERO_RESULTS",
                message=(
                    "No matching schools were returned for the current search parameters. Try broadening "
                    "the budget cap, removing strict day/boarding/gender filters, or searching by school/area name."
                ),
            )
        )
    elif len(filtered) < len(schools):
        notes.append(
            GroundingNote(
                code="PARTIAL_MATCH",
                message=(
                    f"Showing {len(filtered)} of {len(schools)} retrieved listings that matched your additional "
                    "day/boarding, gender, or level preferences."
                ),
            )
        )

    return GroundedSearchResult(
        criteria=criteria,
        total_reported_by_site=total_reported_by_site,
        schools=filtered,
        search_url=search_url,
        notes=notes,
    )
