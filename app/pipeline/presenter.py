from app.schemas import GroundedSearchResult, SchoolRecord


def _format_fee_summary(school: SchoolRecord) -> str:
    if school.fees_unpublished:
        return "Contact School for Fees (unpublished on listing)"
    if school.min_tuition_ugx is not None and school.max_tuition_ugx is not None:
        if school.min_tuition_ugx == school.max_tuition_ugx:
            return f"{school.min_tuition_ugx:,} UGX"
        return f"{school.min_tuition_ugx:,} – {school.max_tuition_ugx:,} UGX"
    if school.summary_fee_text:
        return school.summary_fee_text
    return "Fee details not listed"


def format_grounded_reply(result: GroundedSearchResult) -> str:
    """Build a clear, factual, parent-friendly summary strictly from grounded data."""
    lines: list[str] = []

    if not result.schools:
        lines.append(
            f"I couldn't find any schools matching '{result.criteria.raw_query}' on eschool.ug."
        )
    else:
        header = (
            f"Found {len(result.schools)} matching school(s) on eschool.ug "
            f"(site reported {result.total_reported_by_site} total for this query):"
        )
        lines.append(header)
        lines.append("")

        for idx, school in enumerate(result.schools, start=1):
            meta_parts: list[str] = []
            if school.location:
                meta_parts.append(f"Location: {school.location}")
            if school.level:
                meta_parts.append(f"Level: {school.level}")
            if school.gender:
                meta_parts.append(f"Gender: {school.gender}")
            if school.religion:
                meta_parts.append(f"Religion: {school.religion}")
            if school.boarding_type:
                meta_parts.append(f"Section: {school.boarding_type}")

            lines.append(f"{idx}. **{school.name}**")
            if meta_parts:
                lines.append(f"   - Details: {' | '.join(meta_parts)}")
            lines.append(f"   - Fees: {_format_fee_summary(school)}")
            if school.match_reasons:
                lines.append(f"   - Match & verification: {'; '.join(school.match_reasons)}")

            if school.fee_breakdown:
                top_rows = school.fee_breakdown[:4]
                formatted_rows = [
                    f"{row.category}"
                    + (f" ({row.class_range})" if row.class_range else "")
                    + (f": {row.amount_ugx:,} UGX" if row.amount_ugx is not None else "")
                    for row in top_rows
                ]
                lines.append(f"   - Breakdown rows: {'; '.join(formatted_rows)}")

            if school.phone_numbers:
                lines.append(f"   - Phone: {', '.join(school.phone_numbers)}")
            elif school.email_obfuscated:
                lines.append("   - Email: Protected/obfuscated on listing; check the school profile page")

            if school.detail_url:
                lines.append(f"   - Source: {school.detail_url}")

    if result.notes:
        lines.append("")
        lines.append("**Important Notes:**")
        for note in result.notes:
            lines.append(f"- {note.message}")

    return "\n".join(lines).strip()
