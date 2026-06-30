# Provenance Guard

Provenance Guard is a Flask backend for a creative writing platform. It accepts text submissions, classifies the content as likely AI-generated, likely human-written, or uncertain, returns a confidence-aware transparency label, records structured audit logs, rate-limits submissions, and lets creators appeal a classification.

## Architecture Overview

The submission path is:

```text
POST /submit
  -> validate text and creator_id
  -> run semantic classifier
  -> run stylometric heuristics
  -> run lexical marker scan
  -> combine signal scores into ai_probability
  -> map score to attribution and transparency label
  -> save content record
  -> append structured audit log entry
  -> return JSON response
```

The appeal path is:

```text
POST /appeal
  -> validate content_id and creator_reasoning
  -> find original content record
  -> update status to under_review
  -> append appeal to content record
  -> append structured audit log entry
  -> return confirmation JSON
```

The full architecture diagram is in [planning.md](planning.md) under `## Architecture`.

## Features

- `POST /submit` accepts `text` and `creator_id`, then returns `content_id`, attribution, AI probability, confidence, label text, and signal details.
- Multi-signal detection uses three signals: semantic classifier, stylometric heuristics, and lexical marker scan.
- Confidence scoring exposes both `ai_probability` and `confidence`.
- Transparency labels vary across likely AI, likely human, and uncertain results.
- `POST /appeal` captures creator reasoning, updates the content status to `under_review`, and logs the appeal.
- `GET /log` returns recent structured audit entries.
- Flask-Limiter rate-limits `/submit` at `10 per minute;100 per day`.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Add your Groq key to `.env` if you want the semantic signal to use Groq:

```text
GROQ_API_KEY=your_key_here
GROQ_MODEL=llama-3.3-70b-versatile
```

If `GROQ_API_KEY` is not set, the app uses a deterministic local fallback for the semantic signal so the project remains runnable during grading and demos.

## Run

```bash
source .venv/bin/activate
python app.py
```

Health check:

```bash
curl -s http://localhost:5000/health | python -m json.tool
```

Submit content:

```bash
curl -s -X POST http://localhost:5000/submit \
  -H "Content-Type: application/json" \
  -d '{"text": "The sun dipped below the horizon, painting the sky amber and rose.", "creator_id": "test-user-1"}' \
  | python -m json.tool
```

Appeal a decision:

```bash
curl -s -X POST http://localhost:5000/appeal \
  -H "Content-Type: application/json" \
  -d '{"content_id": "PASTE-CONTENT-ID-HERE", "creator_reasoning": "I wrote this myself and can provide drafts."}' \
  | python -m json.tool
```

View logs:

```bash
curl -s http://localhost:5000/log?limit=5 | python -m json.tool
```

## Detection Signals

### Signal 1: Semantic Classifier

This signal measures holistic writing patterns: generic framing, abstract language, personal context, and whether the text reads like broadly polished AI output. With `GROQ_API_KEY`, it calls Groq's `llama-3.3-70b-versatile` model and asks for a JSON score from `0.0` to `1.0`. Without the key, it uses a deterministic local fallback.

Why I chose it: semantic judgment can catch broad writing patterns that single statistics miss.

What it misses: formal human writing, non-native English, and polished academic prose can look AI-like.

### Signal 2: Stylometric Heuristics

This signal measures sentence length variation, vocabulary diversity, average sentence length, punctuation density, and uppercase/casual irregularity. It returns a score from `0.0` to `1.0`.

Why I chose it: it is independent from semantic classification and provides measurable structural evidence.

What it misses: short poems, technical writing, and highly edited human writing can distort the statistics.

### Signal 3: Lexical Marker Scan

This stretch ensemble signal scans for AI-like stock phrases and human/casual markers. AI-like examples include `it is important to note`, `furthermore`, and `paradigm shift`. Human markers include first-person context, casual phrasing, and concrete personal details.

Why I chose it: it adds a small amount of explainable evidence to the ensemble.

What it misses: it is easy to spoof and receives a smaller weight because phrase matching is brittle.

## Confidence Scoring

Each signal produces an AI-likelihood score from `0.0` to `1.0`. The weighted score becomes `ai_probability`:

| Signal | Weight |
| --- | ---: |
| Semantic classifier | 58% |
| Stylometric heuristics | 25% |
| Lexical marker scan | 17% |

Thresholds:

| AI probability range | Attribution |
| --- | --- |
| `>= 0.78` | `likely_ai` |
| `<= 0.28` | `likely_human` |
| otherwise | `uncertain` |

The AI threshold is intentionally cautious because a false positive against a human creator is more damaging than an uncertain result. The `confidence` field is calculated as `abs(ai_probability - 0.5) * 2`, so a result near `0.5` has low confidence and a result near `0.0` or `1.0` has high confidence.

Smoke-test examples:

| Case | Attribution | AI probability | Confidence | Signal scores |
| --- | --- | ---: | ---: | --- |
| Clearly AI-like text | `likely_ai` | `0.801` | `0.602` | semantic `0.995`, stylometry `0.284`, lexical `0.900` |
| Clearly human-like text | `likely_human` | `0.032` | `0.936` | semantic `0.000`, stylometry `0.126`, lexical `0.000` |
| Formal borderline text | `uncertain` | `0.470` | `0.060` | semantic `0.500`, stylometry `0.407`, lexical `0.460` |
| Edited AI-borderline text | `uncertain` | `0.377` | `0.246` | semantic `0.405`, stylometry `0.318`, lexical `0.370` |

These examples show that the system does not flip at `0.5`; it reserves confident labels for stronger evidence and uses the uncertain label for mixed cases.

## Transparency Labels

| Variant | Exact label text |
| --- | --- |
| High-confidence AI | "AI attribution notice: This submission shows strong signs of AI-generated writing. We are labeling it as likely AI-assisted with high confidence, and the creator may appeal if this is incorrect." |
| High-confidence human | "Human attribution notice: This submission shows strong signs of human-written work. We are labeling it as likely human-written with high confidence, while acknowledging that no detector is perfect." |
| Uncertain | "Attribution notice: We do not have enough evidence to confidently label this submission as AI-generated or human-written. Readers should treat the origin as uncertain, and the creator may provide context or appeal." |

## Appeals Workflow

Creators submit appeals through `POST /appeal` with `content_id` and `creator_reasoning`. The app updates the content record to `under_review`, keeps the appeal reasoning with the original decision, and writes a structured audit entry.

Smoke-test appeal response:

```json
{
  "appeal_received": true,
  "content_id": "3b0ae45d-9928-4ce7-9eaa-41346dc5d0f5",
  "message": "Your appeal was received and the content is now under review.",
  "status": "under_review"
}
```

## Rate Limiting

The `/submit` endpoint uses:

```text
10 per minute;100 per day
```

Reasoning: a real creator is unlikely to submit more than 10 pieces in a minute, so the per-minute limit blocks scripts and accidental rapid retries. The daily limit allows active creators to test many drafts while still limiting abuse.

Smoke-test status codes from 12 rapid submissions:

```text
200
200
200
200
200
200
200
200
200
200
429
429
```

## Audit Log

Audit entries are stored as JSON Lines in `data/audit_log.jsonl` and returned by `GET /log`. Each classification records timestamp, content ID, creator ID, attribution, AI probability, confidence, signal scores, full signal details, status, and a text preview. Appeal entries record the appeal reasoning and original decision.

Sample entries:

```json
{
  "event_type": "submission_classified",
  "content_id": "3b0ae45d-9928-4ce7-9eaa-41346dc5d0f5",
  "creator_id": "clearly_ai-creator",
  "status": "classified",
  "attribution": "likely_ai",
  "ai_probability": 0.801,
  "confidence": 0.602,
  "signal_scores": {
    "semantic": 0.995,
    "stylometry": 0.284,
    "lexical_markers": 0.9
  }
}
```

```json
{
  "event_type": "submission_classified",
  "content_id": "afc77cc2-3968-40c8-a80e-cc7060e03110",
  "creator_id": "clearly_human-creator",
  "status": "classified",
  "attribution": "likely_human",
  "ai_probability": 0.032,
  "confidence": 0.936,
  "signal_scores": {
    "semantic": 0.0,
    "stylometry": 0.126,
    "lexical_markers": 0.0
  }
}
```

```json
{
  "event_type": "appeal_received",
  "content_id": "3b0ae45d-9928-4ce7-9eaa-41346dc5d0f5",
  "creator_id": "clearly_ai-creator",
  "status": "under_review",
  "appeal_reasoning": "I wrote this myself from personal research notes. The formal style is intentional, and I can provide drafts if needed.",
  "original_attribution": "likely_ai",
  "original_ai_probability": 0.801,
  "original_confidence": 0.602
}
```

## Known Limitations

The system can misclassify short poems with repeated lines because low vocabulary diversity and repeated structure can look AI-like to the stylometric signal. Formal human academic writing is another risk because polished transitions and abstract language can resemble AI-generated prose. The lexical marker scan is also easy to manipulate, which is why it has the smallest weight.

For a real deployment, I would add reviewer authentication, private log access, more calibrated evaluation data, creator draft-history signals, and human review tooling.

## Spec Reflection

The spec helped by forcing the label text, thresholds, and appeal workflow to be defined before coding. That made the Flask endpoints straightforward because the response fields and status transitions were already clear.

The implementation diverged from the first scoring-weight draft after smoke testing. The clearly AI-like sample landed just below the high-AI threshold because stylometry was overweighted for short polished text, so I adjusted the ensemble weights to emphasize semantic and lexical evidence while keeping the cautious `0.78` AI threshold.

## AI Usage

1. I directed Codex to extract the Project 4 requirements from the provided `p4.pdf` and turn them into a concrete implementation checklist. I revised the checklist into the project-specific `planning.md` with thresholds, labels, and API contracts.
2. I directed Codex to generate the Flask app skeleton, detection functions, audit logging, and smoke-test script from the plan. I reviewed the first smoke-test output, found that the high-AI sample was still labeled uncertain, and revised the scoring weights before finalizing the README evidence.

## Test Evidence

Run the smoke test:

```bash
source .venv/bin/activate
python scripts/smoke_test.py
```

The current smoke test verifies:

- Four submissions across likely AI, likely human, and uncertain outcomes.
- An appeal that updates status to `under_review`.
- `GET /log` returning structured audit entries.
- Rate limiting producing `429` after 10 rapid submissions.

The latest saved smoke-test output is in `data/smoke_test_results.json`.

After adding `GROQ_API_KEY`, run the Groq verification:

```bash
source .venv/bin/activate
python scripts/groq_verification.py
```

The latest Groq-backed verification output is in `data/groq_verification_results.json`. It verifies that the semantic signal source is `groq`, all three label categories are reachable, appeals update status to `under_review`, audit logs include submission and appeal events, and rate limiting still returns `429`.
