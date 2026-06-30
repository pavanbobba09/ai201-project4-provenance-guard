# Provenance Guard Planning

## Problem Summary

Provenance Guard is a backend service for creative writing platforms. It accepts a text submission, evaluates whether the writing appears AI-generated or human-written, returns a confidence-aware transparency label, records the decision in an audit log, and lets creators appeal a classification.

False positives are more harmful than false negatives in this setting because incorrectly labeling a human writer as AI-generated can damage trust and attribution. The system therefore requires stronger evidence before returning a high-confidence AI label.

## Architecture

```text
Submission flow

Client
  |
  | POST /submit { text, creator_id }
  v
Flask API
  |
  | raw text
  v
Detection pipeline
  |
  |--> Signal 1: semantic classifier
  |       Groq LLM score when GROQ_API_KEY is present
  |       deterministic local fallback when no API key is configured
  |
  |--> Signal 2: stylometric heuristics
  |       sentence variance, vocabulary diversity, punctuation density
  |
  |--> Signal 3: lexical marker scan
          repeated AI-like phrases and personal/casual markers
  |
  | individual signal scores
  v
Confidence scorer
  |
  | combined AI probability + confidence
  v
Transparency label generator
  |
  | attribution result + label text
  v
Audit log + content store
  |
  | structured log entry
  v
JSON response


Appeal flow

Client
  |
  | POST /appeal { content_id, creator_reasoning }
  v
Flask API
  |
  | original content record + appeal reasoning
  v
Content status update
  |
  | status = under_review
  v
Audit log
  |
  | appeal entry linked to original decision
  v
JSON confirmation
```

The submission flow starts with `POST /submit`, validates the creator and text, runs independent detection signals, combines their scores into a single AI probability, maps that score to a user-facing label, stores the content state, writes an audit entry, and returns the decision. The appeal flow starts with `POST /appeal`, checks that the content exists, records the creator's reasoning, changes the content status to `under_review`, writes a linked audit entry, and returns confirmation.

## API Surface

### POST /submit

Request:

```json
{
  "creator_id": "test-user-1",
  "text": "A poem, short story excerpt, blog post, or other text submission."
}
```

Response:

```json
{
  "content_id": "uuid",
  "creator_id": "test-user-1",
  "attribution": "likely_ai | uncertain | likely_human",
  "ai_probability": 0.82,
  "confidence": 0.64,
  "label": "exact transparency label text",
  "status": "classified",
  "signals": {
    "semantic": {},
    "stylometry": {},
    "lexical_markers": {}
  }
}
```

### POST /appeal

Request:

```json
{
  "content_id": "uuid",
  "creator_reasoning": "I wrote this myself and can provide drafts."
}
```

Response:

```json
{
  "content_id": "uuid",
  "status": "under_review",
  "appeal_received": true,
  "message": "Your appeal was received and the content is now under review."
}
```

### GET /log

Returns the most recent structured audit entries:

```json
{
  "entries": []
}
```

## Detection Signals

### Signal 1: Semantic Classifier

Property measured: holistic semantic and stylistic coherence. When `GROQ_API_KEY` is configured, the service asks `llama-3.3-70b-versatile` to return a JSON score from 0.0 to 1.0 where 1.0 means the text strongly reads as AI-generated. If no API key is configured, the service uses a deterministic local fallback so the project remains testable.

Why it may differ between human and AI writing: AI writing often uses broadly polished transitions, balanced paragraph structure, and generic explanatory framing. A semantic classifier can notice those patterns better than a single statistic.

Output: `score`, a float from 0.0 to 1.0, plus a short rationale and a `source` value of `groq` or `local_fallback`.

Blind spot: LLM judgments are not ground truth. They can over-penalize formal human writing, non-native English, or polished academic prose.

### Signal 2: Stylometric Heuristics

Property measured: measurable writing structure, including sentence length variation, vocabulary diversity, average sentence length, and punctuation density.

Why it may differ between human and AI writing: generated text often has more even sentence lengths and a smoother vocabulary profile, while human writing is often more uneven, idiosyncratic, and punctuation-heavy.

Output: `score`, a float from 0.0 to 1.0, plus the component metrics used to calculate it.

Blind spot: poems, short submissions, technical writing, and highly edited human prose can distort these metrics.

### Signal 3: Lexical Marker Scan

Property measured: repeated AI-like framing phrases and human/casual markers. Examples of AI-like markers include "it is important to note", "furthermore", and "paradigm shift"; examples of human markers include first-person personal context, casual uncertainty, and irregular punctuation.

Why it may differ between human and AI writing: generic AI output often leans on stock phrases, while personal human writing often includes concrete lived details and informal markers.

Output: `score`, a float from 0.0 to 1.0, plus matched marker counts.

Blind spot: this signal is easy to spoof and should never decide the classification alone.

## Confidence Scoring

Each signal returns an AI-likelihood score from 0.0 to 1.0. The scorer combines them into `ai_probability`.

Weights:

```text
semantic classifier: 58%
stylometric heuristics: 25%
lexical marker scan: 17%
```

If Groq is unavailable, the semantic signal still returns a deterministic fallback score so the same weighting code can run locally. The response also exposes each signal's source so reviewers can see whether Groq was used.

Thresholds:

```text
ai_probability >= 0.78 -> likely_ai
ai_probability <= 0.28 -> likely_human
otherwise -> uncertain
```

The AI threshold is intentionally higher than the human threshold is low because a false AI accusation is more harmful than letting some AI-assisted content remain uncertain. A score around 0.50 means the system has mixed evidence and should avoid a confident label. A score of 0.60 is still uncertain; a score of 0.95 is a strong likely-AI result.

The `confidence` field is the distance from the uncertain middle, calculated as `abs(ai_probability - 0.5) * 2`. This means values near 0.0 are uncertain and values near 1.0 are strong classifications.

## Transparency Label Design

| Variant | Exact label text |
| --- | --- |
| High-confidence AI | "AI attribution notice: This submission shows strong signs of AI-generated writing. We are labeling it as likely AI-assisted with high confidence, and the creator may appeal if this is incorrect." |
| High-confidence human | "Human attribution notice: This submission shows strong signs of human-written work. We are labeling it as likely human-written with high confidence, while acknowledging that no detector is perfect." |
| Uncertain | "Attribution notice: We do not have enough evidence to confidently label this submission as AI-generated or human-written. Readers should treat the origin as uncertain, and the creator may provide context or appeal." |

## Appeals Workflow

Any creator with a `content_id` can submit an appeal. The appeal request must include `creator_reasoning`, which should explain why the classification is wrong or what additional context the reviewer should know.

When an appeal is received, the system:

1. Looks up the original content record.
2. Appends the creator's reasoning to that record.
3. Changes the content status from `classified` to `under_review`.
4. Writes a structured audit entry linked to the original `content_id`.
5. Returns a confirmation response.

A human reviewer opening the queue would see the content ID, creator ID, original attribution, AI probability, individual signal scores, current status, and appeal reasoning.

Automated re-classification is intentionally excluded because the assignment only requires contested content to be logged and placed under review.

## Anticipated Edge Cases

1. A short poem with repeated phrases may receive a high AI score from stylometry because repetition lowers vocabulary diversity and sentence variation.
2. Formal human academic writing may look AI-like because it uses polished transitions, consistent sentence structure, and abstract wording.
3. A lightly edited AI draft with personal anecdotes may land in the uncertain range because semantic and lexical signals disagree.
4. Very short submissions provide too little evidence, so the stylometric signal should move toward uncertainty rather than overclaim.

## Stretch Feature Plan

I will implement ensemble detection by using three signals instead of the required two. The lexical marker signal receives a smaller weight than the semantic classifier because it adds useful evidence but is easier to manipulate than the semantic or stylometric signals.

## AI Tool Plan

### M3: Submission endpoint + first signal

Spec sections to provide: Architecture, API Surface, and Signal 1. Ask the AI tool to generate a Flask skeleton with `POST /submit`, input validation, a semantic classifier function, and an initial audit log helper. Verify by submitting sample JSON and confirming a response with `content_id`, attribution, confidence fields, and a log entry.

### M4: Second signal + confidence scoring

Spec sections to provide: Detection Signals, Confidence Scoring, Architecture. Ask for stylometric scoring plus the weighted scorer. Verify with four inputs: clearly AI-like, clearly human-like, formal borderline, and lightly edited AI-like prose. Confirm the scores vary and that the individual signal outputs are visible.

### M5: Production layer

Spec sections to provide: Transparency Label Design, Appeals Workflow, API Surface, Architecture. Ask for label mapping, `POST /appeal`, rate limiting, and complete audit entries. Verify all three labels are reachable, appeal changes status to `under_review`, `GET /log` includes at least three entries, and rapid `/submit` calls trigger HTTP 429.
