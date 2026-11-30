import logging
import re
import time
from urllib.parse import parse_qs, urljoin, urlparse
import httpx
from bs4 import BeautifulSoup, Tag

from app.config import settings
from app.schemas import FeeItem, SchoolRecord, SearchCriteria

logger = logging.getLogger(__name__)

_COUNT_RE = re.compile(r"(\d+)\s+of\s+(\d+)\s+schools?(?!\s+selected)", re.IGNORECASE)
_AMOUNT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d[\d,]*(?:\.\d+)?)\s*(k|m|mil|million|thousand)?(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_CLASS_GRADE_RE = re.compile(r"\b[SP][1-7]\b", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?:\+?256|0)\s*[2347]\d{1,2}[\s-]?\d{3}[\s-]?\d{3}")
_WHITESPACE_RE = re.compile(r"\s+")
_BUDGET_PHRASE_RE = re.compile(
    r"\b(?:under|below|less\s+than|up\s+to|max(?:imum)?|at\s+most|min(?:imum)?|above|over|around|about|budget|fees?)\b"
    r"(?:\s+(?:of|is|at))?\s*(?:ugx|ush|shs|ugandan\s+shillings?)?\s*"
    r"\d+(?:[.,]\d+)?\s*(?:k|thousand|m|mil|million)?(?:\s*(?:ugx|ush|shs|ugandan\s+shillings?))?\b",
    re.IGNORECASE,
)

_NON_SCHOOL_PATHS = {
    "/schools",
    "/schools/",
    "/schools/erp",
    "/schools/erp-academics",
    "/schools/erp-fees-management",
    "/schools/erp-attendance",
    "/schools/erp-staff-payroll",
    "/schools/bulk-sms",
    "/schools/list-your-school",
    "/schools/pricing-plans",
    "/schools/request-demo",
    "/schools/features",
    "/find-schools/apply",
    "/find-schools/search",
}


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def _token_to_ugx(num_str: str, suffix: str | None) -> int | None:
    try:
        val = float(num_str.replace(",", ""))
    except ValueError:
        return None
    suf = (suffix or "").lower()
    if suf in {"m", "mil", "million"}:
        amount = int(round(val * 1_000_000))
    elif suf in {"k", "thousand"}:
        amount = int(round(val * 1_000))
    else:
        amount = int(round(val))
    if amount >= 10_000 or suf in {"k", "m", "mil", "million", "thousand"}:
        return amount
    return None


def _parse_ugx_number(raw: str) -> int | None:
    """Parse fee amounts like '990,000', '940K', '1.2M', or '50,000' into integer UGX, ignoring class codes like S1/P1."""
    stripped_classes = _CLASS_GRADE_RE.sub(" ", raw.strip())
    candidates: list[int] = []
    for match in _AMOUNT_TOKEN_RE.finditer(stripped_classes):
        num_str, suffix = match.groups()
        parsed = _token_to_ugx(num_str, suffix)
        if parsed is not None:
            candidates.append(parsed)
    return max(candidates) if candidates else None


def _extract_range_bounds(text: str) -> tuple[int | None, int | None]:
    """Extract (min_ugx, max_ugx) from strings like '550K - 940K' or '750,000 - 1,200,000'."""
    stripped_classes = _CLASS_GRADE_RE.sub(" ", text)
    amounts: list[int] = []
    for m in _AMOUNT_TOKEN_RE.finditer(stripped_classes):
        num_str, suffix = m.groups()
        parsed = _token_to_ugx(num_str, suffix)
        if parsed is not None:
            amounts.append(parsed)
    if not amounts:
        return None, None
    return min(amounts), max(amounts)


def _has_cloudflare_email(container: Tag) -> bool:
    return container.select_one("span.__cf_email__, a[href*='/cdn-cgi/l/email-protection']") is not None


def _parse_total_reported(soup: BeautifulSoup, fallback_count: int) -> int:
    text = _clean_text(soup.get_text(" ", strip=True))
    match = _COUNT_RE.search(text)
    if match:
        return int(match.group(2))
    return fallback_count


def _extract_slug_from_url(url: str) -> str | None:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    if qs.get("slug") and qs["slug"][0].strip():
        return qs["slug"][0].strip()
    path_parts = [p for p in parsed.path.split("/") if p]
    return path_parts[-1] if path_parts else None


def _is_likely_school_detail_href(href: str, base_url: str) -> bool:
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
        return False
    full_url = urljoin(base_url, href)
    parsed_base = urlparse(base_url)
    parsed_link = urlparse(full_url)

    if parsed_link.netloc and parsed_base.netloc and parsed_link.netloc != parsed_base.netloc:
        return False

    path = parsed_link.path.rstrip("/") or "/"
    qs = parse_qs(parsed_link.query)

    if path == "/find-schools" and qs.get("slug") and qs["slug"][0].strip():
        return True

    if path in _NON_SCHOOL_PATHS or path.startswith("/schools/erp"):
        return False
    if "district=" in parsed_link.query or "county=" in parsed_link.query or "location=" in parsed_link.query:
        return False

    return bool(re.match(r"^/(?:find-schools/)?schools?/[^/]+$", path))


def _find_school_cards(soup: BeautifulSoup, base_url: str) -> list[Tag]:
    """Locate individual school card containers from the primary search results grid."""
    selectors = [
        "article.card",
        "article.school-card",
        "div.school-card",
        "div.school-item",
        "li.school-item",
        "div[class*='school'][class*='card']",
        "div[class*='school'][class*='result']",
    ]
    for sel in selectors:
        matched = [
            el for el in soup.select(sel)
            if any(_is_likely_school_detail_href(a["href"], base_url) for a in el.find_all("a", href=True))
        ]
        if matched:
            first_row = matched[0].find_parent("div", class_=lambda c: c and "row" in c)
            if first_row is not None:
                row_cards = [el for el in matched if el.find_parent("div", class_=lambda c: c and "row" in c) is first_row]
                if row_cards:
                    return row_cards
            return matched

    seen_ids: set[int] = set()
    cards: list[Tag] = []
    for anchor in soup.find_all("a", href=True):
        if not _is_likely_school_detail_href(anchor["href"], base_url):
            continue
        card = anchor.find_parent(["article", "li"])
        if card is None:
            cur = anchor.find_parent("div")
            while cur is not None:
                classes = " ".join(cur.get("class") or [])
                if "row" in classes.split():
                    break
                if cur.find(["h1", "h2", "h3", "h4", "h5"]) or len(_clean_text(cur.get_text(" ", strip=True))) > 40:
                    card = cur
                    break
                cur = cur.find_parent("div")
        target = card if card is not None else anchor
        if id(target) not in seen_ids:
            seen_ids.add(id(target))
            cards.append(target)
    return cards


def parse_search_results(html: str, base_url: str, source_url: str) -> tuple[int, list[SchoolRecord]]:
    """Parse `/find-schools/search` HTML into total reported count and SchoolRecord list."""
    soup = BeautifulSoup(html, "html.parser")
    total_reported = _parse_total_reported(soup, 0)

    for chrome_tag in soup.find_all(["nav", "header", "footer"]):
        chrome_tag.decompose()

    cards = _find_school_cards(soup, base_url)
    records: list[SchoolRecord] = []
    seen_detail_urls: set[str] = set()

    for card in cards:
        school_anchors = [
            a for a in card.find_all("a", href=True) if _is_likely_school_detail_href(a["href"], base_url)
        ]
        link_el = school_anchors[0] if school_anchors else card.find("a", href=True)

        name = ""
        heading_el = card.find(["h1", "h2", "h3", "h4", "h5"])
        if heading_el:
            name = _clean_text(heading_el.get_text(" ", strip=True))
        if not name or name.lower() == "view":
            for a in school_anchors:
                txt = _clean_text(a.get_text(" ", strip=True))
                if txt and txt.lower() != "view":
                    name = txt
                    break
        if not name and link_el:
            img = link_el.find("img", alt=True)
            if img and _clean_text(img["alt"]):
                name = _clean_text(img["alt"])
            else:
                name = _clean_text(link_el.get_text(" ", strip=True))
        if not name or name.lower() == "view":
            continue

        detail_url: str | None = None
        slug: str | None = None
        if link_el and link_el.get("href"):
            candidate_url = urljoin(base_url, link_el["href"])
            if _is_likely_school_detail_href(candidate_url, base_url):
                if candidate_url in seen_detail_urls:
                    continue
                seen_detail_urls.add(candidate_url)
                detail_url = candidate_url
                slug = _extract_slug_from_url(detail_url)

        card_text = _clean_text(card.get_text(" ", strip=True))
        fees_unpublished = bool(re.search(r"contact\s+school\s+for\s+fees", card_text, re.IGNORECASE))

        fee_matches = card.find_all(
            string=re.compile(r"(ugx|\d+\s*k|\d{3},\d{3}|contact\s+school\s+for\s+fees)", re.IGNORECASE)
        )
        cleaned_fee_parts: list[str] = []
        for node in fee_matches:
            txt = _clean_text(str(node))
            if txt and txt not in cleaned_fee_parts:
                cleaned_fee_parts.append(txt)
        summary_fee_text: str | None = " | ".join(cleaned_fee_parts) if cleaned_fee_parts else None

        min_ugx, max_ugx = (None, None) if fees_unpublished else _extract_range_bounds(summary_fee_text or card_text)

        location_el = card.select_one("[class*='location'], [class*='address']")
        location = _clean_text(location_el.get_text(" ", strip=True)) if location_el else None

        records.append(
            SchoolRecord(
                name=name,
                slug=slug,
                detail_url=detail_url,
                location=location,
                summary_fee_text=summary_fee_text,
                fees_unpublished=fees_unpublished,
                min_tuition_ugx=min_ugx,
                max_tuition_ugx=max_ugx,
                email_obfuscated=_has_cloudflare_email(card),
                verified_source_url=source_url,
            )
        )

    if total_reported == 0:
        total_reported = len(records)
    return total_reported, records


def enrich_school_from_detail(record: SchoolRecord, detail_html: str, detail_url: str) -> SchoolRecord:
    """Enrich a SchoolRecord using the main DOM of a school detail page (avoiding <meta>, nav, and forms)."""
    soup = BeautifulSoup(detail_html, "html.parser")
    for tag in soup.find_all(["meta", "nav", "header", "footer", "form"]):
        tag.decompose()

    body = soup.body or soup
    body_text = _clean_text(body.get_text(" ", strip=True))

    h1 = body.find("h1")
    if h1 and _clean_text(h1.get_text()):
        record.name = _clean_text(h1.get_text())

    for row in body.find_all(["li", "p", "div"]):
        if row.find(["table", "form"]) or row.find_parent(["table", "form"]):
            continue
        row_text = _clean_text(row.get_text(" ", strip=True))
        if len(row_text) > 160:
            continue
        lower_row = row_text.lower()
        if "religion:" in lower_row and not record.religion:
            record.religion = _clean_text(row_text.split(":", 1)[1])
        elif "gender:" in lower_row and not record.gender:
            record.gender = _clean_text(row_text.split(":", 1)[1])
        elif ("district:" in lower_row or "location:" in lower_row) and not record.location:
            record.location = _clean_text(row_text.split(":", 1)[1])
        elif ("type:" in lower_row or "section:" in lower_row) and not record.boarding_type:
            if any(k in lower_row for k in ("day", "boarding", "mixed")):
                record.boarding_type = _clean_text(row_text.split(":", 1)[1]) if ":" in row_text else row_text

    fee_items: list[FeeItem] = []
    for table in body.find_all("table"):
        headers = [_clean_text(th.get_text(" ", strip=True)) for th in table.find_all("th")]
        for tr in table.find_all("tr"):
            cells = [_clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["td", "th"])]
            if not cells or cells == headers:
                continue
            row_joined = " | ".join(cells)
            amount_ugx = _parse_ugx_number(row_joined)
            class_range = None
            for col in cells:
                if re.search(
                    r"\b(s[1-6](\s*(to|-)\s*s[1-6])?|p[1-7](\s*(to|-)\s*p[1-7])?|all\s+classes)\b",
                    col,
                    re.IGNORECASE,
                ):
                    class_range = col
                    break
            category = cells[0] if cells else "Fee Item"
            frequency = "One-time" if "admission" in row_joined.lower() else ("Per Term" if amount_ugx else None)
            fee_items.append(
                FeeItem(
                    category=category,
                    class_range=class_range,
                    amount_ugx=amount_ugx,
                    frequency=frequency,
                    raw_text=row_joined,
                )
            )

    if fee_items:
        record.fee_breakdown = fee_items
        numeric_fees = [item.amount_ugx for item in fee_items if item.amount_ugx is not None]
        if numeric_fees:
            record.min_tuition_ugx = min(numeric_fees)
            record.max_tuition_ugx = max(numeric_fees)
            record.fees_unpublished = False

    has_tuition_amount = any(item.amount_ugx is not None and item.amount_ugx >= 100_000 for item in fee_items)
    if re.search(r"contact\s+school\s+for\s+fees", body_text, re.IGNORECASE) and not has_tuition_amount:
        record.fees_unpublished = True
        record.summary_fee_text = record.summary_fee_text or "Contact School for Fees"

    phones = list(dict.fromkeys(_PHONE_RE.findall(body_text)))
    if phones:
        record.phone_numbers = phones[:5]
    record.email_obfuscated = record.email_obfuscated or _has_cloudflare_email(body)
    record.verified_source_url = detail_url
    return record


def _build_search_keyword(criteria: SearchCriteria) -> str:
    raw = criteria.keyword or criteria.raw_query
    cleaned = _BUDGET_PHRASE_RE.sub(" ", raw)
    return _clean_text(cleaned)


class EschoolClient:
    """Async adapter for querying eschool.ug search and detail pages."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._external_client = client is not None
        self._client = client or httpx.AsyncClient(
            timeout=settings.http_timeout_seconds,
            headers={"User-Agent": settings.user_agent, "Accept": "text/html,application/xhtml+xml"},
            follow_redirects=True,
        )

    async def close(self) -> None:
        if not self._external_client:
            await self._client.aclose()

    async def search_schools(self, criteria: SearchCriteria) -> tuple[int, list[SchoolRecord], str]:
        params: dict[str, str | int] = {}
        keyword = _build_search_keyword(criteria)
        if keyword:
            params["q"] = keyword
        if criteria.min_fees_ugx is not None:
            params["min_fees"] = criteria.min_fees_ugx
        if criteria.max_fees_ugx is not None and criteria.budget_mode.value == "strict_max":
            params["max_fees"] = criteria.max_fees_ugx
        if criteria.district_or_area:
            params["location"] = criteria.district_or_area.upper()
        if criteria.county_or_division:
            params["county"] = criteria.county_or_division.upper()
        if criteria.gender and criteria.gender != "any":
            params["gender"] = criteria.gender
        if criteria.boarding_type and criteria.boarding_type != "any":
            accommodation_map = {
                "day": "Day",
                "boarding": "Boarding",
                "day_and_boarding": "Day & Boarding",
            }
            if criteria.boarding_type in accommodation_map:
                params["accomadation"] = accommodation_map[criteria.boarding_type]

        search_url = f"{settings.eschool_base_url.rstrip('/')}{settings.eschool_search_path}"
        started = time.perf_counter()
        resp = await self._client.get(search_url, params=params)
        resp.raise_for_status()

        actual_url = str(resp.url)
        total_reported, records = parse_search_results(resp.text, settings.eschool_base_url, actual_url)
        logger.info(
            "eschool search ok: filters=%s status=%s in %.0f ms, %d parsed (site reports %d)",
            sorted(params),
            resp.status_code,
            (time.perf_counter() - started) * 1000,
            len(records),
            total_reported,
        )

        for record in records[: settings.max_detail_fetches]:
            if not record.detail_url:
                continue
            try:
                detail_resp = await self._client.get(record.detail_url)
                detail_resp.raise_for_status()
                enrich_school_from_detail(record, detail_resp.text, str(detail_resp.url))
            except httpx.HTTPError as exc:
                logger.warning("eschool detail fetch failed for %s (%s)", record.detail_url, exc.__class__.__name__)
                continue

        return total_reported, records, actual_url
