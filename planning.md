# Provenance Guard — Planning

## 1. Overview

Provenance Guard is a backend service for creative writing platforms. A creator submits text;
the system decides whether the writing reads as **AI-generated**, **human-written**, or
**uncertain**, attaches a confidence-aware transparency label, records the decision in an audit
log, and lets the creator appeal.

**Core design principle — asymmetric error cost.** On a writing platform, falsely labeling a
human's work as AI (a false positive) is more damaging than missing some AI content (a false
negative). Every threshold and weighting choice below favors *not* accusing a human unless the
evidence is strong.

---

## 2. Architecture

```text
SUBMISSION FLOW

  Client
    │  POST /submit { text, creator_id }
    ▼
  Flask API ───────────── validate text + creator_id
    │  raw text
    ▼
  Detection pipeline
    │
    ├─▶ Signal 1  Semantic classifier    → score 0–1   (Groq LLM, or local fallback)
    ├─▶ Signal 2  Stylometric heuristics  → score 0–1   (sentence/vocab/punctuation stats)
    └─▶ Signal 3  Lexical marker scan      → score 0–1   (AI vs. human phrase counts)
    │  three signal scores
    ▼
  Confidence scorer ──── weighted blend → ai_probability + confidence
    │  ai_probability
    ▼
  Label generator ────── threshold map → attribution + label text
    │  decision
    ▼
  Content store + audit log ── persist record, append JSONL entry
    │
    ▼
  JSON response { content_id, attribution, ai_probability, confidence, label, signals }


APPEAL FLOW

  Client
    │  POST /appeal { content_id, creator_reasoning }
    ▼
  Flask API ───────────── validate, look up content_id
    │  original record + reasoning
    ▼
  Status update ──────── status = under_review, attach reasoning
    │
    ▼
  Audit log ──────────── append appeal entry linked to original decision
    │
    ▼
  JSON confirmation { content_id, status: under_review, appeal_received }
```

**Submission narrative.** `POST /submit` validates input, runs three independent signals,
blends their scores into one `ai_probability`, maps that to an attribution and label, stores the
record, writes an audit entry, and returns the decision.

**Appeal narrative.** `POST /appeal` confirms the content exists, records the creator's
reasoning, flips status to `under_review`, writes a linked audit entry, and returns confirmation.
No automated re-classification — a human reviewer handles the queue.

---

## 3. The Five Required Questions

### Q1 — Detection signals

Three signals, each measuring a different property of the text. Each returns a float `0.0–1.0`
where higher = more AI-like.

| # | Signal | Measures | Output | Blind spot |
|---|--------|----------|--------|------------|
| 1 | **Semantic classifier** | Holistic meaning + style coherence | `score` 0–1 + rationale + source | LLM is not ground truth; over-penalizes formal/academic/non-native prose |
| 2 | **Stylometric heuristics** | Structure: sentence-length variance, type-token ratio, avg sentence length, punctuation density | `score` 0–1 + raw metrics | Poems, short text, technical writing distort the stats |
| 3 | **Lexical marker scan** | Stock AI phrases vs. personal/casual human markers | `score` 0–1 + match counts | Trivially spoofed; never decides alone |

Signal 1 uses Groq `llama-3.3-70b-versatile` when `GROQ_API_KEY` is set, else a deterministic
local fallback so the project stays runnable for grading. Signals are genuinely distinct: one is
**semantic**, one is **structural**, one is **lexical**.

**Combination:** weighted sum →

```text
ai_probability = 0.58·semantic + 0.25·stylometry + 0.17·lexical
```

Semantic carries the most weight (most informative); lexical carries the least (easiest to fake).

### Q2 — Uncertainty representation

`ai_probability` is the blended 0–1 AI-likelihood. It maps to attribution by threshold:

```text
ai_probability >= 0.78  →  likely_ai
ai_probability <= 0.28  →  likely_human
otherwise               →  uncertain
```

The AI threshold (0.78) sits far above center while the human threshold (0.28) sits closer —
this is the asymmetric-cost principle in action: we demand strong evidence before an AI label.

**What 0.6 means:** mixed evidence leaning slightly AI, but *not enough to accuse* → stays
`uncertain`. Only 0.78+ earns an AI label.

A separate `confidence` field communicates strength to the user:

```text
confidence = abs(ai_probability - 0.5) * 2
```

So 0.5 → confidence 0.0 (genuine coin-flip), and 0.0 or 1.0 → confidence 1.0 (decisive).
This keeps "which side" (attribution) separate from "how sure" (confidence).

### Q3 — Transparency label design

| Variant | Exact text |
|---------|-----------|
| **High-confidence AI** | "AI attribution notice: This submission shows strong signs of AI-generated writing. We are labeling it as likely AI-assisted with high confidence, and the creator may appeal if this is incorrect." |
| **High-confidence human** | "Human attribution notice: This submission shows strong signs of human-written work. We are labeling it as likely human-written with high confidence, while acknowledging that no detector is perfect." |
| **Uncertain** | "Attribution notice: We do not have enough evidence to confidently label this submission as AI-generated or human-written. Readers should treat the origin as uncertain, and the creator may provide context or appeal." |

Every variant names a path to appeal or context — no label is a dead end for the creator.

### Q4 — Appeals workflow

- **Who:** any creator holding a `content_id`.
- **What they provide:** `creator_reasoning` — why the call is wrong or what context to add.
- **What the system does on receipt:**
  1. Look up the original content record.
  2. Append the reasoning to that record.
  3. Change status `classified → under_review`.
  4. Write an audit entry linked to the original `content_id`.
  5. Return confirmation.
- **What a reviewer sees in the queue (`GET /appeals`):** content ID, creator ID, original
  attribution, AI probability, individual signal scores, current status, and appeal reasoning.
- **Out of scope:** automated re-classification. Contested content is only logged and queued for
  a human, as the spec requires.

### Q5 — Anticipated edge cases

1. **Repetitive simple poem** — low vocabulary diversity + uniform line length push the
   stylometric signal toward AI even when human-written.
2. **Formal academic prose** — polished transitions and abstract wording read AI-like to both
   semantic and lexical signals.
3. **Lightly edited AI draft with personal anecdotes** — semantic and lexical signals disagree,
   landing it in `uncertain` (the honest answer).
4. **Very short submissions** — too little evidence; stylometry scales its score toward 0.5
   rather than overclaiming.

---

## 4. False-Positive Trace

A human writer submits formal prose. Signals push `ai_probability` to ~0.70. Because 0.70 < 0.78,
attribution is **uncertain**, not `likely_ai` — the cautious threshold prevents a false accusation.
`confidence` is `abs(0.70-0.5)*2 = 0.40`, so the label honestly signals doubt. If the score *had*
crossed 0.78, the AI label still invites appeal; the creator submits `POST /appeal` with reasoning,
status flips to `under_review`, and a human reviewer takes over. The asymmetry is enforced in
three places: threshold gap, confidence math, and an always-available appeal.

---

## 5. API Surface

### POST /submit

```json
// request
{ "creator_id": "test-user-1", "text": "A poem, story excerpt, or blog post." }

// response
{
  "content_id": "uuid",
  "creator_id": "test-user-1",
  "status": "classified",
  "attribution": "likely_ai | uncertain | likely_human",
  "ai_probability": 0.82,
  "confidence": 0.64,
  "label": "exact transparency label text",
  "signals": { "semantic": {}, "stylometry": {}, "lexical_markers": {} }
}
```

### POST /appeal

```json
// request
{ "content_id": "uuid", "creator_reasoning": "I wrote this myself and can provide drafts." }

// response
{ "content_id": "uuid", "status": "under_review", "appeal_received": true,
  "message": "Your appeal was received and the content is now under review." }
```

### GET /log

Returns recent structured audit entries: `{ "entries": [ ... ] }`. Optional `?limit=N`.

### GET /appeals

Returns the human-reviewer queue: all records with status `under_review`.

---

## 6. Stretch Feature — Ensemble Detection

Required minimum is 2 signals; this build ships **3** (semantic, stylometry, lexical) with a
documented weighting (0.58 / 0.25 / 0.17). Lexical gets the smallest weight because phrase
matching is the most brittle and easiest to game; semantic gets the largest because it is the most
informative single signal.

---

## 7. AI Tool Plan

### M3 — Submission endpoint + first signal
- **Provide:** Architecture, API Surface, Signal 1.
- **Ask for:** Flask skeleton with `POST /submit`, input validation, semantic classifier function,
  initial audit-log helper.
- **Verify:** submit sample JSON → response has `content_id`, attribution, confidence; log entry
  written.

### M4 — Second signal + confidence scoring
- **Provide:** Detection Signals, Uncertainty Representation, Architecture.
- **Ask for:** stylometric scoring function + weighted scorer.
- **Verify:** four inputs (clear AI, clear human, formal borderline, edited AI) → scores vary
  meaningfully; individual signal scores visible; confirm scorer matches the documented
  thresholds (AI tools sometimes drift from the spec).

### M5 — Production layer
- **Provide:** Transparency Label Design, Appeals Workflow, API Surface, Architecture.
- **Ask for:** label mapping, `POST /appeal`, rate limiting, complete audit entries.
- **Verify:** all three labels reachable; appeal flips status to `under_review`; `GET /log` shows
  ≥3 entries; rapid `/submit` calls return HTTP 429.
