# LeadLens AI — Quality Assurance Report

## 1. Scope

This report covers the final autonomous lead enrichment pipeline: public website discovery, browser rendering, context reduction, schema-constrained LLM extraction, source validation, conditional search, confidence calculation, error handling, and structured JSON output.

The release was tested through deterministic unit and integration fixtures, a real Chromium DOM test, a live three-company extraction run, output validation, and manual source review. Structural correctness is distinct from factual accuracy and completeness.

## 2. Automated test results

**Test date:** 20 December 2026  
**Environment:** Windows PowerShell, Python virtual environment, Playwright Chromium  
**Command:**

```powershell
$env:RUN_BROWSER_TESTS = "1"
python -m unittest discover -v
```

| Metric | Observed result |
| --- | ---: |
| Tests discovered | 37 |
| Tests passed | 37 |
| Failures | 0 |
| Errors | 0 |
| Skipped | 0 |
| Execution time | 2.818 seconds |

| Test area | Coverage | Result |
| --- | --- | --- |
| Browser and navigation | Real JavaScript-rendered DOM fixture; mocked link discovery, 404, timeout, robot policy and access restriction handling | Pass |
| Preprocessing | DOM text extraction, deduplication, context budget, preserving contact and contiguous role evidence | Pass |
| Structured output | Required schema fields, exact excerpt binding, unknown IDs and unsupported numerical claims | Pass |
| Data accuracy | Public email validation, leadership affiliation, title normalization and testimonial speaker rejection | Pass |
| Search | Conditional invocation, first-party page discovery, URL scope and identity matching | Pass |
| API resilience | Mocked authentication failure, rate-limit backoff, malformed output retry and usage accounting | Pass |
| Workflow | Multi-domain isolation, empty content handling, recovery and merging, contact retention on LLM outage, checkpoint output | Pass |
| Confidence | Deterministic score, missing-field handling and bounded values | Pass |

The simulated HTTP failures and exception messages in the test log are deliberate fixtures demonstrating error handling, not real run failures. The real-browser fixture exercises JavaScript rendering; the other browser/API cases use deterministic mocked responses to isolate behavior.

## 3. Live extraction results

**Run date:** 19 December 2026  
**Sample file:** [outputs/output.json](../outputs/output.json)  
**Model:** Groq GPT-OSS 120B  

```powershell
python main.py --domains postman.com supabase.com vapi.ai
```

| Domain | Status | Pages retrieved | Public contacts | Leaders | Confidence | Reported tokens | Estimated LLM cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| postman.com | ok | 9 | 3 | 1 | 0.90 | 4,875 | 0.00182687 |
| supabase.com | ok | 8 | 4 | 0 | 0.70 | 8,491 | 0.00302965 |
| vapi.ai | ok | 8 | 0 | 2 | 0.75 | 8,037 | 0.00286691 |
| **Total** | **3/3 ok** | **25** | **7** | **3** | — | **21,403** | **0.00772343** |

The observed batch duration was approximately 2 minutes and 39 seconds. The reported cost uses configured LLM token rates and excludes Tavily search charges, cached-token discounts and requests without reported usage. The Vapi LLM rate-limit retry recovered successfully.

| Domain | Initial raw HTML characters | Initial context characters | Character reduction |
| --- | ---: | ---: | ---: |
| postman.com | 3,978,336 | 14,452 | 99.64% |
| supabase.com | 2,103,816 | 14,494 | 99.31% |
| vapi.ai | 4,841,192 | 14,476 | 99.70% |

The character reduction measures the initial raw HTML versus the serialized initial LLM context. It is not an independently measured token reduction and does not include recovery contexts.

## 4. Output validation

```powershell
python -m leadlens.check_output outputs/output.json
```

**Observed result:** PASSED — all three expected domains contain valid structured records with source references and overview/ICP evidence.

The actual run output is retained unchanged. The checker verifies output structure and evidence bookkeeping; it does not independently establish semantic accuracy. An `ok` status indicates the presence of overview and target audience with consistent evidence, not exhaustive contact or leadership recovery.

## 5. Factual source review

| Company | Reviewed evidence | Result |
| --- | --- | --- |
| Postman | [Official company information](https://www.postman.com/company/about-postman), [contact page](https://www.postman.com/company/contact-us), [sales page](https://www.postman.com/pricing/get-started-postman-plans) | Product overview, API-focused audience, public contact addresses, and CEO/co-founder Abhinav Asthana are supported. |
| Supabase | [Homepage](https://supabase.com/), [contact page](https://supabase.com/contact-us) | Postgres platform overview, developer audience and four public contact addresses are supported. Leadership was not recovered. |
| Vapi | [Homepage](https://vapi.ai/), [Enhanced Security Mode](https://vapi.ai/blog/enhanced-security), [VapiCon article](https://vapi.ai/blog/vapicon-2026-round-up-recordings) | Voice AI platform and developer audience are supported. Nikhil Gupta and Jordan Dearsley are explicitly identified as Co-founder/CTO and CEO, respectively. |

Public generic addresses are published for particular purposes (including support, legal, privacy, security and events); they are not necessarily appropriate channels for unsolicited sales outreach.

## 6. Observed limitations and resilience

- Supabase leadership was not recovered despite a focused search/recovery pass. This is an extraction coverage limitation, not proof that leadership information is unavailable.
- Postman leadership coverage is not exhaustive, and Vapi generic email coverage remains empty.
- Search was exercised, but no LinkedIn profile URL met the evidence criteria. No unverified profile links were inserted.
- Four nonfatal 404 page attempts were recorded across Supabase and Vapi. Both records completed, demonstrating page-level and domain-level failure isolation.
- Confidence is a deterministic completeness/evidence heuristic; it is not a probability of factual accuracy.
- Websites, access policies, API availability and search indexing change over time. Results and latency may differ on later runs.
- Source and affiliation checks reduce hallucination and misattribution risk, but do not guarantee full semantic entailment or exhaustive identity verification.

## 7. Release checks

| Check | Status |
| --- | --- |
| Browser-enabled 37-test suite | Passed |
| Live run against all three required domains | Passed |
| Structured JSON output validator | Passed |
| Manual source review of extracted leaders and contact data | Completed |
| Original live JSON preserved | Completed |
| Missing or ambiguous facts left unfilled | Completed |

Before publishing the GitHub repository, confirm that `.env`, API keys, virtual environments, caches, and other local artifacts are excluded. A fresh run is not required to reproduce the included sample, but reviewers can generate a new output using their own credentials.

**Final decision:** The implementation is suitable for submission with the documented coverage limitations. The included live sample is genuine, and the final browser-enabled test suite passed without failures.
