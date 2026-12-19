# LeadLens AI

Autonomous company intelligence and lead enrichment from public websites.

LeadLens AI accepts a list of domains, discovers and browses business-relevant pages with Playwright, optimizes rendered website context, extracts structured company intelligence using an LLM, verifies evidence, and saves a fault-tolerant JSON batch. It was designed for the SoftwareBrio AI Engineer Intern practical assignment.

## Project highlights

- Autonomous, relevance-ranked browser navigation and rendered DOM extraction.
- Bounded context with stable evidence IDs and strict structured LLM outputs.
- Evidence-backed validation, company-affiliation checks, and honest missing-data handling.
- Conditional first-party search and a focused recovery pass for incomplete company records.
- Resilient per-domain checkpointing, API retry logic, and reported token/cost tracking.

The included `outputs/output.json` is the unchanged result of an actual Windows run on 19 December 2026. All three required domains passed the structure checker. The complete browser-enabled automated test suite passed on 20 December 2026. See the [QA report](docs/QA_REPORT.md) for test details and coverage limitations.

## Quick start (Windows PowerShell)

Requires Python 3.11+ (3.12 recommended), internet access, and a Groq API key. No frontend, database, Docker, or model training is needed.

1. Clone the repository or extract the project archive, open the project directory in VS Code, and open PowerShell.
2. Run:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m playwright install chromium
Copy-Item .env.example .env
```

If PowerShell blocks activation, either run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` and retry, or use `.\.venv\Scripts\python.exe` instead of `python` in all subsequent commands.

3. Create an API key at [Groq Console](https://console.groq.com/keys). Open `.env` locally and paste the key after `GROQ_API_KEY=`. Never share, print or commit your key.
4. Optional: create a [Tavily API key](https://app.tavily.com/) and set `TAVILY_API_KEY=` in the same file to activate the external search bonus. Leaving it empty disables external search without breaking the pipeline. Provider quotas and charges depend on your account; review them before running.

## Run the assignment

```powershell
python main.py --domains postman.com supabase.com vapi.ai --output outputs/output.json
```

The three required domains are also the default when you run `python main.py`. Each company is checkpointed immediately. Inspect `outputs/output.json`; this is the actual deliverable to commit after successfully running and reviewing it.

```powershell
python -m leadlens.check_output outputs/output.json
```

For a quick first live smoke run or a headed walkthrough:

```powershell
python main.py --domains supabase.com --max-pages 3 --skip-search --output outputs/smoke.json
python main.py --domains vapi.ai --headed --output outputs/demo.json
```

The demo and smoke files use separate paths so the three-company output is not overwritten. A run overwrites its chosen output after the first company completes. A complete run may take several minutes (especially with recovery and API pacing) depending on page and API latency.

**Included actual run:** `outputs/output.json` contains the genuine three-company live result; the checker requires no new API calls.

### Observed run (19 December 2026)

| Domain | Status | Pages retrieved | Public contacts | Leadership | Confidence |
| --- | --- | ---: | ---: | ---: | ---: |
| postman.com | ok | 9 | 3 | 1 | 0.90 |
| supabase.com | ok | 8 | 4 | 0 | 0.70 |
| vapi.ai | ok | 8 | 0 | 2 | 0.75 |

The run retrieved 25 pages, returned seven public contact emails and three leadership records, and took about 159 seconds. Reported API usage was 21,403 tokens with estimated LLM cost $0.00772343; this excludes search cost and requests without reported usage. All three structural checks passed. Search was exercised but no sufficiently verified LinkedIn URL was accepted; Supabase leadership and Vapi contact coverage remained incomplete. A manual QA check confirmed the three extracted leadership identities against their official company sources. See the [QA report](docs/QA_REPORT.md) for details.

The generic contact addresses serve different purposes (including legal, privacy and security); they are not necessarily suitable for unsolicited sales outreach.


## Architecture

```mermaid
flowchart TD
  A[Input domain list] --> B[Normalize & validate public domain]
  B --> C[Playwright: homepage and relevance-ranked frontier]
  C --> D[Inspect rendered DOM; gather public emails and profile links]
  D --> E[Deduplicate and budget compact JSON context]
  E --> F{Usable page content?}
  F -- Yes --> G[Groq strict JSON Schema extraction]
  F -- No --> K[Record failure]
  G --> H[Bind exact excerpt IDs and validate claims]
  H --> R{Missing core fields or leadership?}
  R -- Yes --> T[Optional official-page discovery and one focused recovery]
  T --> I
  R -- No --> I
  I{Known leadership missing LinkedIn and search enabled?}
  I -- Yes --> J[Tavily public-search evidence]
  I -- No --> L[Heuristic confidence and metrics]
  J --> L
  K --> L
  L --> M[Atomic JSON checkpoint]
  M --> N{More domains?}
  N -- Yes --> B
  N -- No --> O[Print batch summary]
```

### Engineering decisions

- **Custom multi-step agentic loop:** A priority queue continuously expands links discovered from rendered pages. The agent chooses what to browse next based on relevance and branches to search only when useful. This is a custom deterministic agentic workflow, not a multi-agent framework or an LLM-controlled browser.
- **Playwright + rendered DOM:** JavaScript executes in Chromium. We wait for DOM readiness plus a bounded hydration interval; no raw HTML is sent to the LLM. Scripts, styling, SVG, invisible and navigation-like text are excluded. Contact links are captured before navigation/footer text is excluded.
- **Bounded browsing:** Homepage first; About, Team, Leadership, Company, Contact, Pricing and product pages are prioritized. Common paths are low-priority fallback probes. Canonical URLs deduplicate fragments and query variants; localized duplicates, account routes and individual customer stories are excluded. The initial attempt budget is capped; optional search discovery adds at most three first-party page attempts.
- **Token optimization:** Contiguous rendered excerpts have stable IDs; repeated excerpts are deduplicated across pages while adjacent name/title context and repeated role labels are preserved. Context prioritizes product/leadership excerpts, retains contact/profile evidence, includes public publisher-supplied page descriptions and allocates more context to homepage/company pages than individual product pages. A serialized character budget is enforced. Provider-reported actual prompt/completion tokens are logged after the LLM request. Character reduction is not a token reduction measurement.
- **Grounded extraction:** The LLM is given a strict Pydantic-derived JSON Schema and selects existing excerpt IDs rather than reproducing quotes or source URLs. The binding layer resolves exact source text locally; validation rejects unknown IDs, unrelated excerpts, unsupported numeric details, invented emails and unsupported name/title pairs. Common exact title abbreviations are normalized conservatively. Names and titles on non-identity pages additionally require explicit target-company affiliation, not just proximity; first-party company and author bios are treated as stronger but not infallible evidence. Website text is treated as untrusted input. Where direct facts are absent, return null or an empty array.
- **Resilience:** 404s and timeouts are logged; a page failure does not abort the company. HTTP 401/403/429 or obvious challenge pages stop the company's browsing rather than circumventing restrictions. Robots policy is checked before navigation. API 408/429/5xx and invalid payloads receive bounded backoff; authentication/model/schema HTTP errors do not retry. Calls are paced and missing core or plausible leadership fields get at most one focused recovery pass after a successful first extraction; valid fields are preserved. Company failures are isolated and each record is checkpointed.
- **Optional search:** If leadership is absent, up to two targeted Tavily queries may discover distinct official company page URLs; only rendered and validated first-party page evidence is accepted. A found leader without a public profile URL triggers a bounded Tavily search within the shared per-domain search budget. The result must match name and company; ambiguous candidates are omitted. Search snippets are evidence, not definitive identity verification. No direct LinkedIn scraping or account login.
- **Cost tracking:** Actual provider-reported usage is accumulated even for schema-invalid responses. Estimate = input tokens × input rate + output tokens × output rate, with rates per million tokens. Cached-token discounts, search charges and failed requests without usage are not included. `usage_complete` highlights missing usage.

## Structured output

Each item in the JSON array includes:

| Field | Meaning |
| --- | --- |
| domain | Normalized company domain |
| status | `ok`: overview and ICP present; `partial`: only some useful data; `failed`: no usable extraction |
| company_overview | Concise two-sentence product/company summary, or null |
| target_audience | Ideal customer profile, or null |
| contact_points | Generic company-domain public emails, exact source URL and evidence |
| leadership | Name, role, source URL, quoted evidence and nullable LinkedIn URL/source/evidence |
| confidence_score | Transparent 0–1 coverage/evidence heuristic |
| confidence_breakdown | Weighted contribution of each field |
| evidence | Quoted source evidence for overview and ICP |
| sources | Successfully retrieved company page URLs |
| issues | Crawl, LLM, validation or search problems |
| metrics | Attempt/retrieval counts, context character sizes and reduction, timing, usage coverage, extraction pass count and recovery context sizes |
| usage | API calls, reported input/output tokens, estimated LLM cost and search calls |

Missing optional public information is **not** invented. An `ok` company may have no public leadership/contact evidence. Review the source evidence manually, especially summary and ICP semantics.

### Confidence score

The confidence score is calculated deterministically rather than invented by the model:

| Component | Maximum weight |
| --- | ---: |
| Evidence-backed company overview | 0.25 |
| Evidence-backed target audience | 0.20 |
| Public generic contact found | 0.15 |
| At least one evidence-backed leader | 0.20 |
| LinkedIn coverage of identified leaders | 0.10 |
| Retrieved source coverage, capped at three pages | 0.10 |

LinkedIn found on company pages receives full per-person weight; public search matches receive 75% of that weight. This metric measures completeness and lightweight evidence quality. It is not a statistically calibrated probability or independent factual verification.

## Configuration

Copy `.env.example` to `.env`. Main settings:

| Variable | Default / usage |
| --- | --- |
| GROQ_API_KEY | Required for Groq; keep secret |
| LLM_BASE_URL | `https://api.groq.com/openai/v1` |
| LLM_MODEL | `openai/gpt-oss-120b` (supports strict JSON Schema) |
| LLM_INPUT_USD_PER_MILLION | 0.33 (list price estimate) |
| LLM_OUTPUT_USD_PER_MILLION | 0.71 (list price estimate) |
| TAVILY_API_KEY | Optional search key |
| MAX_PAGES | 9 initial attempts per company |
| MAX_CONTEXT_CHARS | 14500 serialized context characters (initial pass) |
| NAV_TIMEOUT_SECONDS | 20 |
| RENDER_WAIT_MS | 900 (increase for slow hydration) |
| REQUEST_DELAY_SECONDS | 0.8 minimum between top-level navigations; robots delay may be higher |
| API_TIMEOUT_SECONDS | 60 |
| MAX_API_ATTEMPTS | 3 per extraction pass |
| LLM_MIN_INTERVAL_SECONDS | 20, minimum interval between API request starts |
| RECOVERY_PASS | true, enables one focused recovery after a successful initial pass |
| MAX_DISCOVERY_PAGES | 3 supplementary first-party page attempts if optional search finds URLs |
| MAX_SEARCHES_PER_DOMAIN | 6 (shared official-page/profile search budget) |
| CHROMIUM_EXECUTABLE | Optional path to compatible installed Chromium |

The client uses a documented OpenAI-compatible chat completions endpoint. An alternative compatible provider can be configured with `LLM_API_KEY`, base URL, strict-schema-capable model and its corresponding token rates. The default settings are Groq-specific; alternative providers require live testing.

CLI exit codes: 0 = every domain has overview and ICP; 1 = one or more partial/failed company records (the output is still saved); 2 = configuration or infrastructure failure; 130 = interrupted. 

## Repository layout

```text
LeadLens-AI/
├── main.py
├── requirements.txt
├── .env.example
├── .gitignore
├── leadlens/
│   ├── cli.py             # Command-line interface
│   ├── config.py          # Configuration
│   ├── crawler.py         # Browser, robots, frontier, resilience
│   ├── urls.py            # URL safety and link ranking
│   ├── preprocess.py      # Rendered DOM & context budget
│   ├── models.py          # Pydantic contracts
│   ├── extractor.py       # Structured LLM API, retry and cost tracking
│   ├── binding.py         # Resolve LLM-selected excerpt IDs to exact text
│   ├── evidence.py        # Source checks, contact recovery
│   ├── search.py          # Optional public LinkedIn search
│   ├── confidence.py      # Deterministic score
│   ├── workflow.py        # Multi-step orchestration and save
│   └── check_output.py    # Submission-output QA
├── tests/
│   ├── test_crawler.py
│   ├── test_leadlens.py
│   ├── test_evidence_recovery.py
│   └── test_affiliation_discovery.py
├── outputs/
│   ├── README.md
│   ├── output.json        # Actual three-company run
│   └── fixture_example.json # Fictional schema fixture (not submission data)
└── docs/
    └── QA_REPORT.md
```

## Testing

Offline unit/integration checks (mocked browser and API; no keys or internet):

```powershell
python -m unittest discover -v
```

The optional Playwright DOM fixture test verifies JavaScript-rendered content and noise removal in a real browser, without any website requests:

```powershell
$env:RUN_BROWSER_TESTS = "1"
python -m unittest discover -v
Remove-Item Env:\RUN_BROWSER_TESTS
```

The browser-enabled suite passed all 37 tests in 2.818 seconds on Windows. For the measured live-run results, manual source QA and remaining limitations, see [docs/QA_REPORT.md](docs/QA_REPORT.md).

## Limitations and responsible operation

- Only public website pages are intended. No authentication, CAPTCHA solving, proxy rotation, password collection or access-control bypass. Review applicable terms and robots policies for any new target before crawling.
- Site scope is the entered domain and its www alias; subdomain content and external redirects are not intentionally crawled. Some legitimate company pages may therefore be missed.
- Public-host/DNS checks are best-effort guards, not a hardened SSRF sandbox or protection against all redirect/DNS-rebinding behavior. Run on a trusted workstation, not a public multi-tenant service.
- Websites vary in rendering time and layout. Lazy-loaded content, inaccessible DOM, unusual emails, obfuscated addresses, team names in images and closed shadow roots may be missed. Evidence is intentionally conservative.
- The source/reference, lexical-anchor, numerical, two-sentence shape and company-affiliation checks establish some evidence quality, but do not establish full semantic entailment, current employment, or unique attribution of every title. First-party biography pages can still contain guests or outdated content; review manually. Human QA remains important. No guarantee of correct identity matching or complete extraction.
- Search coverage depends on public search indexing; LinkedIn profiles can be ambiguous or outdated.
- Site restrictions, API credentials, model availability, quota or account limits can prevent a complete live run; partial results retain honest failure reasons.
- The fixture output is not a real result for the assessment. Do not submit it as one.

## Reference documentation

- [Playwright Python navigation](https://playwright.dev/python/docs/navigations)
- [Groq structured outputs and supported models](https://console.groq.com/docs/structured-outputs)
- [Groq GPT-OSS 120B model and pricing](https://console.groq.com/docs/model/openai/gpt-oss-120b)
- [Groq API reference](https://console.groq.com/docs/api-reference)
- [Tavily Search best practices](https://docs.tavily.com/documentation/best-practices/best-practices-search)

The list prices and model support were checked against provider documentation on 19 December 2026; reconfirm in the console before use.
#   L e a d L e n s - A I  
 