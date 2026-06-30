import json
import math
import os
import re
import statistics
from typing import Any, Dict, List


AI_THRESHOLD = 0.78
HUMAN_THRESHOLD = 0.28

SIGNAL_WEIGHTS = {
    "semantic": 0.58,
    "stylometry": 0.25,
    "lexical_markers": 0.17,
}

LABELS = {
    "likely_ai": (
        "AI attribution notice: This submission shows strong signs of AI-generated "
        "writing. We are labeling it as likely AI-assisted with high confidence, "
        "and the creator may appeal if this is incorrect."
    ),
    "likely_human": (
        "Human attribution notice: This submission shows strong signs of "
        "human-written work. We are labeling it as likely human-written with high "
        "confidence, while acknowledging that no detector is perfect."
    ),
    "uncertain": (
        "Attribution notice: We do not have enough evidence to confidently label "
        "this submission as AI-generated or human-written. Readers should treat "
        "the origin as uncertain, and the creator may provide context or appeal."
    ),
}

AI_MARKERS = [
    "it is important to note",
    "it is essential",
    "furthermore",
    "moreover",
    "in conclusion",
    "transformative",
    "paradigm shift",
    "stakeholders",
    "various sectors",
    "responsible deployment",
    "ethical implications",
    "numerous benefits",
    "plays a crucial role",
    "in today's digital age",
    "underscore",
    "delve",
]

HUMAN_MARKERS = [
    "honestly",
    "ok so",
    "i ",
    "i'm",
    "i've",
    "my ",
    "friend",
    "probably",
    "kinda",
    "sort of",
    "dragged",
    "way too",
    "lol",
]

ABSTRACT_TERMS = [
    "society",
    "implications",
    "stakeholders",
    "framework",
    "approach",
    "deployment",
    "paradigm",
    "innovation",
    "efficiency",
    "landscape",
    "sectors",
    "collaboration",
    "responsible",
]


def clamp(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return max(lower, min(upper, value))


def round_score(value: float) -> float:
    return round(clamp(value), 3)


def words(text: str) -> List[str]:
    return re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text.lower())


def split_sentences(text: str) -> List[str]:
    sentences = [part.strip() for part in re.split(r"[.!?]+", text) if part.strip()]
    return sentences or [text.strip()]


def count_markers(lower_text: str, markers: List[str]) -> int:
    return sum(lower_text.count(marker) for marker in markers)


def parse_json_object(raw: str) -> Dict[str, Any]:
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
    cleaned = re.sub(r"```$", "", cleaned).strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


def local_semantic_signal(text: str, source: str = "local_fallback") -> Dict[str, Any]:
    lower_text = text.lower()
    token_list = words(text)
    word_count = max(len(token_list), 1)

    ai_marker_count = count_markers(lower_text, AI_MARKERS)
    human_marker_count = count_markers(lower_text, HUMAN_MARKERS)
    abstract_count = sum(1 for token in token_list if token in ABSTRACT_TERMS)
    first_person_count = sum(1 for token in token_list if token in {"i", "me", "my", "mine", "we", "our"})
    contractions = len(re.findall(r"\b\w+'(?:m|re|ve|ll|d|t|s)\b", lower_text))
    question_or_exclaim = text.count("?") + text.count("!")

    abstract_density = abstract_count / word_count
    personal_density = first_person_count / word_count

    score = 0.50
    score += min(ai_marker_count, 5) * 0.075
    score += clamp(abstract_density * 4.0, 0, 0.18)
    score -= min(human_marker_count, 5) * 0.06
    score -= clamp(personal_density * 3.0, 0, 0.16)
    score -= min(contractions, 4) * 0.035
    score -= min(question_or_exclaim, 4) * 0.025

    if word_count < 30:
        score = (score * 0.65) + (0.50 * 0.35)

    return {
        "name": "semantic",
        "source": source,
        "score": round_score(score),
        "rationale": (
            "Local semantic proxy used generic framing, abstract wording, "
            "personal context, and casual language markers."
        ),
        "features": {
            "word_count": word_count,
            "ai_marker_count": ai_marker_count,
            "human_marker_count": human_marker_count,
            "abstract_density": round(abstract_density, 3),
            "personal_density": round(personal_density, 3),
            "contractions": contractions,
        },
    }


def semantic_signal(text: str) -> Dict[str, Any]:
    api_key = os.getenv("GROQ_API_KEY")
    model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    if not api_key:
        return local_semantic_signal(text)

    try:
        from groq import Groq

        client = Groq(api_key=api_key)
        completion = client.chat.completions.create(
            model=model,
            temperature=0,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a cautious content provenance classifier for a "
                        "creative writing platform. Return JSON only with keys "
                        "ai_score and rationale. ai_score must be a number from "
                        "0.0 to 1.0 where 1.0 means strong evidence of AI-generated "
                        "writing. Avoid overclaiming; formal human writing can look "
                        "AI-like."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        "Classify this text for provenance. Return only JSON.\n\n"
                        f"{text}"
                    ),
                },
            ],
        )
        raw_content = completion.choices[0].message.content or "{}"
        parsed = parse_json_object(raw_content)
        score = round_score(float(parsed.get("ai_score", 0.5)))
        rationale = str(parsed.get("rationale", "Groq returned a score."))
        return {
            "name": "semantic",
            "source": "groq",
            "model": model,
            "score": score,
            "rationale": rationale[:500],
        }
    except Exception as exc:
        fallback = local_semantic_signal(text, source="local_fallback_after_groq_error")
        fallback["error"] = str(exc)[:240]
        return fallback


def stylometric_signal(text: str) -> Dict[str, Any]:
    token_list = words(text)
    word_count = len(token_list)
    sentence_list = split_sentences(text)
    sentence_lengths = [len(words(sentence)) for sentence in sentence_list if words(sentence)]

    if not sentence_lengths:
        sentence_lengths = [word_count]

    avg_sentence_length = statistics.mean(sentence_lengths) if sentence_lengths else 0.0
    sentence_std = statistics.pstdev(sentence_lengths) if len(sentence_lengths) > 1 else 0.0
    coefficient_variation = sentence_std / avg_sentence_length if avg_sentence_length else 0.0
    type_token_ratio = len(set(token_list)) / word_count if word_count else 0.0
    punctuation_count = len(re.findall(r"[,:;!?-]", text))
    punctuation_per_100_words = (punctuation_count / word_count) * 100 if word_count else 0.0
    uppercase_words = len(re.findall(r"\b[A-Z]{2,}\b", text))

    uniform_sentence_score = clamp((0.58 - coefficient_variation) / 0.58)
    low_vocabulary_score = clamp((0.76 - type_token_ratio) / 0.36)
    long_sentence_score = clamp((avg_sentence_length - 14.0) / 14.0)
    smooth_punctuation_score = 1.0 - clamp(abs(punctuation_per_100_words - 7.0) / 13.0)
    casual_irregularity_penalty = clamp((uppercase_words + text.count("?") + text.count("!")) / 5.0)

    if word_count < 30:
        evidence_scale = 0.65
    elif word_count < 60:
        evidence_scale = 0.85
    else:
        evidence_scale = 1.0

    raw_score = (
        0.34 * uniform_sentence_score
        + 0.26 * low_vocabulary_score
        + 0.22 * long_sentence_score
        + 0.18 * smooth_punctuation_score
    )
    raw_score = raw_score - (0.12 * casual_irregularity_penalty)
    score = (raw_score * evidence_scale) + (0.50 * (1.0 - evidence_scale))

    return {
        "name": "stylometry",
        "source": "heuristic",
        "score": round_score(score),
        "features": {
            "word_count": word_count,
            "sentence_count": len(sentence_list),
            "avg_sentence_length": round(avg_sentence_length, 2),
            "sentence_length_stddev": round(sentence_std, 2),
            "sentence_length_cv": round(coefficient_variation, 3),
            "type_token_ratio": round(type_token_ratio, 3),
            "punctuation_per_100_words": round(punctuation_per_100_words, 2),
            "uppercase_words": uppercase_words,
        },
    }


def lexical_marker_signal(text: str) -> Dict[str, Any]:
    lower_text = text.lower()
    ai_marker_count = count_markers(lower_text, AI_MARKERS)
    human_marker_count = count_markers(lower_text, HUMAN_MARKERS)
    transition_count = len(
        re.findall(r"\b(furthermore|moreover|therefore|additionally|consequently)\b", lower_text)
    )
    personal_detail_count = len(
        re.findall(r"\b(coffee|ramen|porch|friend|downtown|yesterday|today|my|i)\b", lower_text)
    )

    score = 0.46
    score += min(ai_marker_count, 6) * 0.075
    score += min(transition_count, 4) * 0.045
    score -= min(human_marker_count, 6) * 0.055
    score -= min(personal_detail_count, 5) * 0.035

    return {
        "name": "lexical_markers",
        "source": "heuristic",
        "score": round_score(score),
        "features": {
            "ai_marker_count": ai_marker_count,
            "human_marker_count": human_marker_count,
            "transition_count": transition_count,
            "personal_detail_count": personal_detail_count,
        },
    }


def classify_ai_probability(ai_probability: float) -> str:
    if ai_probability >= AI_THRESHOLD:
        return "likely_ai"
    if ai_probability <= HUMAN_THRESHOLD:
        return "likely_human"
    return "uncertain"


def generate_label(attribution: str) -> str:
    return LABELS.get(attribution, LABELS["uncertain"])


def run_pipeline(text: str) -> Dict[str, Any]:
    signals = {
        "semantic": semantic_signal(text),
        "stylometry": stylometric_signal(text),
        "lexical_markers": lexical_marker_signal(text),
    }

    weighted_sum = 0.0
    for signal_name, weight in SIGNAL_WEIGHTS.items():
        weighted_sum += signals[signal_name]["score"] * weight

    ai_probability = round_score(weighted_sum)
    confidence = round(abs(ai_probability - 0.5) * 2.0, 3)
    attribution = classify_ai_probability(ai_probability)

    return {
        "attribution": attribution,
        "ai_probability": ai_probability,
        "confidence": confidence,
        "label": generate_label(attribution),
        "signals": signals,
        "weights": SIGNAL_WEIGHTS,
        "thresholds": {
            "likely_ai_at_or_above": AI_THRESHOLD,
            "likely_human_at_or_below": HUMAN_THRESHOLD,
        },
    }
