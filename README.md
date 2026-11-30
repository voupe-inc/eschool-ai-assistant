# eSchool Parent Search Assistant (`eschool-agent`)

An AI-assisted, grounded school discovery service built for **Halvek Technologies (eSchool)** that translates a parent's natural-language school preferences into structured search criteria, queries the live `eschool.ug` directory, and returns factual, verifiable recommendations with explicit uncertainty and fee caveats.

## 1. Setup, Configuration, and Running the Application

### Prerequisites

* **Python 3.11+** (tested on Python 3.11 and 3.12)

* Optional: **Docker** and **Docker Compose**

* Optional: An OpenAI-compatible API key (`LLM_API_KEY`) for LLM-assisted structured extraction when deterministic rules encounter open-ended phrasing.

### Local Installation

1. **Clone the repository and navigate into the project root:**

   ```
   git clone https://github.com/voupe-inc/eschool-ai-assistant.git
   cd eschool-ai-assistant
   
   ```

2. **Create and activate a virtual environment:**

   ```
   python3 -m venv .venv
   source .venv/bin/activate   # On Windows: .venv\Scripts\activate
   
   ```

3. **Install the package and development/test dependencies:**

   ```
   pip install --upgrade pip
   pip install -e ".[dev]"
   
   ```

4. **Configure environment variables:**
   Copy `.env.example` to `.env` (do **not** commit real API keys to version control):

   ```
   cp .env.example .env
   
   ```

   Supported environment variables in `.env`:

   | Variable | Default | Description | 
   | ----- | ----- | ----- | 
   | `APP_NAME` | `eschool.ug Parent Search Assistant` | Service display name | 
   | `ESCHOOL_BASE_URL` | `https://eschool.ug` | Base URL for the eSchool directory | 
   | `ESCHOOL_SEARCH_PATH` | `/find-schools/search` | Public search endpoint path | 
   | `HTTP_TIMEOUT_SECONDS` | `12.0` | Timeout for upstream HTTP requests | 
   | `MAX_DETAIL_FETCHES` | `5` | Max school profile pages fetched per query for deep enrichment | 
   | `LOG_LEVEL` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) | 
   | `USER_AGENT` | `EschoolParentAssistant/1.0 (+reference-search)` | HTTP User-Agent header | 
   | `LLM_API_KEY` | `""` | Optional API key for LLM structured extraction fallback | 
   | `LLM_MODEL` | `gpt-4o-mini` | Model used when `LLM_API_KEY` is configured (`.env.example` ships with `gemini-2.5-flash` and Google's OpenAI-compatible endpoint) | 
   | `LLM_BASE_URL` | `None` | Optional custom OpenAI-compatible base URL | 

### Running the API Server

Start the FastAPI server using Uvicorn:

```
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

```

* **Health Check:** `GET http://localhost:8000/health`

* **Interactive API Docs (Swagger UI):** `http://localhost:8000/docs`

* **Chat Search Endpoint:** `POST http://localhost:8000/chat`

### Logging and Request Tracing

Every request gets a correlation id (taken from an incoming `X-Request-ID` header, otherwise generated) that appears in every log line and in the `X-Request-ID` response header, so one parent's request can be followed across all layers:

```
2026-11-30 22:40:01,120 INFO app.pipeline.orchestrator [a1b2c3d4e5f6] Criteria: level=secondary area=None max_fees=1200000 budget_mode=strict_max turn=1
2026-11-30 22:40:01,640 INFO app.adapters.eschool_client [a1b2c3d4e5f6] eschool search ok: filters=['max_fees', 'q'] status=200 in 512 ms, 2 parsed (site reports 6)
2026-11-30 22:40:01,652 INFO app.main [a1b2c3d4e5f6] POST /chat -> 200 in 538 ms
```

Logs record criteria, timings, result counts, grounding note codes and failures (rejected input, upstream errors, LLM fallback). The parent's message text is not logged at `INFO` level.

### Running with Docker Compose

```
cp .env.example .env
docker compose up --build

```

### Running the Test Suite

All unit and integration tests run offline using `pytest` and mocked `httpx` transports/HTML fixtures:

```
pytest -v

```

## 2. Design Explanation

### A. System Architecture

The application is structured as a **5-layer deterministic-first pipeline** exposed via FastAPI (`app/main.py`) and orchestrated by `SearchPipelineOrchestrator` (`app/pipeline/orchestrator.py`):

1. **Layer 1 — Input Guard (`app/pipeline/input_guard.py`):**

   * Validates input types, strips ASCII control characters, normalizes whitespace, enforces a 500-character ceiling, and rejects prompt-injection patterns before any downstream processing or upstream network calls occur.

2. **Layer 2 — Structured Criteria Extraction (`app/pipeline/interpreter.py`):**

   * Converts raw natural-language text (plus multi-turn `pending_criteria` state) into a strongly typed `SearchCriteria` Pydantic model (`app/schemas.py`).

3. **Layer 3 — eSchool Directory Adapter (`app/adapters/eschool_client.py`):**

   * Translates `SearchCriteria` into HTTP query parameters against `https://eschool.ug/find-schools/search`, parses HTML result cards via BeautifulSoup, and enriches the top matching records (`max_detail_fetches`) by inspecting their individual school profile pages (`/schools/<slug>`).

4. **Layer 4 — Deterministic Grounding & Verification (`app/pipeline/grounding.py`):**

   * Applies secondary post-fetch checks (gender, boarding/day section, school level) where structured metadata is available and attaches explicit `GroundingNote` warnings when fees are unpublished, strict caps exclude unpriced listings, or summary fee text diverges from per-class fee tables.

5. **Layer 5 — Grounded Response Presentation (`app/pipeline/presenter.py`):**

   * Formats only verified fields from `GroundedSearchResult` into a readable response, displaying exact UGX ranges, fee breakdown rows, contact phone numbers (or noting Cloudflare email obfuscation), source profile URLs, and caveats without fabricating missing attributes.

### B. Converting Natural-Language Requests into Search Criteria

Natural-language parsing uses a **hybrid deterministic + LLM structured-output** strategy:

* **Deterministic Extraction First:** Fast regex and domain-specific rules parse Ugandan currency shorthand (`720k` $\rightarrow$ `720,000`, `1.2m` $\rightarrow$ `1,200,000`, `UGX 1 million` $\rightarrow$ `1,000,000`), distinguish budget modifiers (`under`/`below`/`at most` $\rightarrow$ `BudgetMode.STRICT_MAX` vs. `around`/`about` $\rightarrow$ `BudgetMode.FLEXIBLE`), recognize class codes (`P1`–`P7` $\rightarrow$ `primary`, `S1`–`S6` $\rightarrow$ `secondary`, `nursery`/`kindergarten` $\rightarrow$ `nursery`), extract boarding (`day`, `boarding`, `day_and_boarding`), gender (`girls`, `boys`, `mixed`), and Ugandan districts/suburbs (`Kampala`, `Wakiso`, `Mukono`, `Kisugu`, `Gayaza`, etc.), and strip filler/budget tokens to isolate clean school-name keywords.

* **LLM Structured Output Assist:** When `LLM_API_KEY` is configured and deterministic rules cannot identify core anchors (`level`, `max_fees_ugx`, `district_or_area`), `interpret_query` invokes OpenAI Structured Outputs (`response_format=SearchCriteria`, `temperature=0`) to map nuanced phrasing into the exact same `SearchCriteria` schema, preserving multi-turn `turn_count` and falling back gracefully to heuristics on API failure.

### C. Integration with `eschool.ug` & Technical Limitations

Rather than building a local school database or synthetic dataset, `EschoolClient` queries the live public search endpoint (`https://eschool.ug/find-schools/search`) and parses the returned HTML.

During inspection of `eschool.ug`, several real-world integration constraints were identified and handled explicitly:

1. **Unpublished Fees (`"Contact School for Fees"`):** Many schools do not publish tuition figures on search cards. When `max_fees` is passed to `eschool.ug`, unpriced schools are excluded by the site's filter. The assistant surfaces a `STRICT_FEE_FILTER_EXCLUDED_UNPRICED` note so parents understand why some well-known schools may not appear under a strict budget cap.

2. **Summary Fee Ranges vs. Class/Section Breakdowns:** Search cards often display a single summary figure or range (e.g., `750,000 - 1,200,000`), whereas school detail pages contain HTML `<table>` breakdowns by class (`S1–S3`, `S4`, `S5–S6`) or day vs. boarding status. `enrich_school_from_detail` parses these tables while stripping class labels (`S1`–`S6`, `P1`–`P7`) so class numbers are never misread as currency amounts.

3. **HTML Metadata Quirks & Chrome Noise:** Detail pages contain `<meta name="description">` tags (e.g., founding dates like `1967`) and navigation/form elements that can pollute text extraction. The parser explicitly decomposes `<meta>`, `<nav>`, `<header>`, `<footer>`, and `<form>` tags before reading the main DOM.

4. **Filter Coverage Mismatch on the Public Search Form:** While parents frequently ask for granular criteria such as administrative division/sub-county (e.g., *Central Division*), specific entry class (*Senior One*), admission availability status, or minimum fees, the public search interface exposes limited filter parameters (`q`, `max_fees`, `district`, `gender`, `accomadation`) and does not reliably expose live admission vacancy flags in public HTML. Rather than guessing, the assistant maps supported filters directly, applies secondary checks where profile metadata exists, and clearly notes unverified criteria.

5. **Cloudflare Email Obfuscation:** Email addresses on `eschool.ug` are protected via Cloudflare (`__cf_email__` / `/cdn-cgi/l/email-protection`). Instead of outputting garbled strings, the adapter flags `email_obfuscated = True` and directs parents to the verified school profile URL.

### D. Why This AI Integration & Technical Approach Was Chosen

* **Separation of Concerns:** AI/NLP interpretation is isolated strictly within Layer 2 (`interpreter.py`), outputting a validated Pydantic contract (`SearchCriteria`). Layers 3–5 operate deterministically on verified HTML data, preventing the LLM from hallucinating school names, fees, or admission statuses.

* **Grounded School Data:** School names, fees, contacts and source URLs come only from parsed `eschool.ug` HTML. By separating `SchoolRecord` extraction from presentation and attaching explicit `GroundingNote` objects, the assistant never claims a school satisfies a criterion it could not verify. The LLM is used only to propose search filters; it never writes school facts. When the LLM path runs, its parsed filters (including any fee cap) are used as returned, which is a known limitation listed in section F.

* **Low Latency & Cost Efficiency:** Handling clear patterns deterministically avoids unnecessary LLM round-trips on straightforward queries while still supporting LLM structured extraction when configured.

### E. Handling Ambiguity, Missing Information, and Failures

* **Incomplete or Ambiguous Requests:** If a request lacks a school level, specific school keyword, and location (e.g., *"schools under 800k"* or *"I need a good school"*), the pipeline pauses before hitting `eschool.ug`, stores `pending_criteria` in session state, and asks a bounded clarifying question with `FollowUpOption` choices (capped at 2 turns or bypassed immediately if `search_now=true`).

* **Missing School Fields:** Fields absent from search cards or detail pages remain `None` (or `fees_unpublished=True`) and are omitted or explicitly flagged rather than inferred.

* **Zero Results:** Returns a clear message alongside a `ZERO_RESULTS` grounding note suggesting concrete ways to broaden the search (e.g., raising the fee cap or relaxing boarding/gender filters).

* **Upstream Failures & Invalid Input:** Malformed, blank, overlength, or prompt-injection inputs are rejected with HTTP `400` in `input_guard.py`; individual detail-page fetch errors (`httpx.HTTPError`) are caught gracefully so partial search results still return without crashing the request.

### F. What I Would Improve With More Time

1. **Upstream Resilience:** A failed search request already returns a grounded `UPSTREAM_UNAVAILABLE` note instead of crashing, and failed detail-page fetches are skipped. Next steps are retries with backoff for transient errors and an HTTP `502`/`503` status for outages, so callers can tell a degraded reply from a normal one.

2. **Remaining Query Alignment with `eschool.ug`:** `min_fees`, `location` and `county` are already passed to the search endpoint. Target admission class (`S1`, `P1`, etc.) is captured in `SearchCriteria` and checked during grounding, but the public search form does not filter on it, so it cannot be applied upstream.

3. **Trust Boundary for Numbers from the LLM:** When LLM extraction runs, its fee cap replaces the one parsed by the deterministic rules. I would keep rule-parsed numbers whenever they exist, and use the LLM only to fill fields the rules left empty.

4. **LLM Extraction for Complex Multi-Constraint Queries:** Trigger LLM structured extraction for rich multi-clause queries (sub-divisions, entry class, budget nuance), not only when `level`, `max_fees_ugx` and `district_or_area` are all empty.

5. **Persistent Session Store and Caching:** Replace the in-memory `_SESSION_STATE` dictionary (no expiry, single process only) with Redis and a TTL, and briefly cache parsed school pages so consecutive queries do not re-scrape the site.

6. **Feedback Loop and Scope Control:** Add a "was this helpful?" rating with an option to reach an administrator on a thumbs-down, recorded for measuring answer quality, and refuse clearly off-topic requests before spending any model tokens.

7. **Per-School Match Rationale:** Show a "Why it matches / What to verify" line under each school comparing the parent's criteria against verified and unverified fields.

## 3. Demonstration Examples

Below are three end-to-end examples illustrating how the assistant processes requests through `/chat`.

### Example 1: Request with Clearly Specified Search Criteria

**Parent Request (`POST /chat`):**

```
{
  "message": "secondary schools under 1.2m"
}

```

**Interpreted `SearchCriteria`:**

```
{
  "raw_query": "secondary schools under 1.2m",
  "keyword": "secondary",
  "district_or_area": null,
  "max_fees_ugx": 1200000,
  "budget_mode": "strict_max",
  "boarding_type": "any",
  "gender": "any",
  "level": "secondary",
  "religion": null,
  "clarification_needed": null,
  "suggested_options": [],
  "turn_count": 1
}

```

**Grounded Response (`ChatResponse` summary):**

```
Found 2 matching school(s) on eschool.ug (site reported 6 total for this query):

1. **Mbogo High School**
   - Fees: Contact School for Fees (unpublished on listing)
   - Source: https://eschool.ug/schools/mbogo-high-school

2. **King Fahad Islamic Secondary School**
   - Details: Location: Busega, Kampala | Religion: Muslim | Gender: mixed
   - Fees: 750,000 – 1,200,000 UGX
   - Breakdown rows: Day Tuition (S1-S4): 750,000 UGX; Boarding Tuition (S1-S4): 1,200,000 UGX
   - Email: Protected/obfuscated on listing; check the school profile page
   - Source: https://eschool.ug/schools/king-fahad-islamic-ss

**Important Notes:**
- Applied a strict max_fees cap of 1,200,000 UGX on eschool.ug; listings without published fees ('Contact School for Fees') are excluded by that filter.
- One or more matching schools list 'Contact School for Fees' rather than published tuition figures; verify term fees directly with the school.
- King Fahad Islamic Secondary School shows summary text ('750,000 - 1,200,000') alongside class/section fee rows; confirm the exact class (e.g., S1–S3, S4, S5–S6) and day/boarding tier.

```

### Example 2: Request with Missing or Ambiguous Information (Multi-Turn Clarification)

**Turn 1 — Parent Request (`POST /chat`):**

```
{
  "message": "schools under 800k",
  "session_id": "parent-session-01"
}

```

**Interpreted `SearchCriteria` (Turn 1):**

```
{
  "raw_query": "schools under 800k",
  "keyword": "",
  "district_or_area": null,
  "max_fees_ugx": 800000,
  "budget_mode": "strict_max",
  "boarding_type": "any",
  "gender": "any",
  "level": "any",
  "clarification_needed": "To find schools within UGX 800,000, which level should we target? Pick one option below:",
  "suggested_options": [
    { "label": "Primary school", "value": "primary", "field": "level" },
    { "label": "Secondary school", "value": "secondary", "field": "level" },
    { "label": "Nursery / Kindergarten", "value": "nursery", "field": "level" },
    { "label": "Any level (search now)", "value": "any", "field": "level" }
  ],
  "turn_count": 1
}

```

**Assistant Reply (Turn 1 — pauses upstream search and asks bounded question):**

```
To find schools within UGX 800,000, which level should we target? Pick one option below:

- **Primary school**
- **Secondary school**
- **Nursery / Kindergarten**
- **Any level (search now)**

```

**Turn 2 — Parent Follow-Up (`POST /chat` with same `session_id`):**

```
{
  "message": "Primary school",
  "session_id": "parent-session-01"
}

```

The orchestrator merges `pending_criteria` (`max_fees_ugx: 800000`, `budget_mode: "strict_max"`) with `level: "primary"`, `keyword: "primary"`, `turn_count: 2`, clears `clarification_needed`, and executes the search on `eschool.ug`.

### Example 3: Request That Returns No Suitable Results

**Parent Request (`POST /chat`):**

```
{
  "message": "girls boarding school in Gulu under 100k"
}

```

**Interpreted `SearchCriteria`:**

```
{
  "raw_query": "girls boarding school in Gulu under 100k",
  "keyword": "",
  "district_or_area": "Gulu",
  "max_fees_ugx": 100000,
  "budget_mode": "strict_max",
  "boarding_type": "boarding",
  "gender": "girls",
  "level": "any",
  "clarification_needed": null,
  "suggested_options": [],
  "turn_count": 1
}

```

**Grounded Response (`ChatResponse` summary):**

```
I couldn't find any schools matching 'girls boarding school in Gulu under 100k' on eschool.ug.

**Important Notes:**
- Applied a strict max_fees cap of 100,000 UGX on eschool.ug; listings without published fees ('Contact School for Fees') are excluded by that filter.
- No matching schools were returned for the current search parameters. Try broadening the budget cap, removing strict day/boarding/gender filters, or searching by school/area name.

```