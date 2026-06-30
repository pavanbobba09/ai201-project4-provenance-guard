import json
import os
import shutil
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STORE_DIR = PROJECT_ROOT / "data" / "groq_verification_store"
RESULTS_PATH = PROJECT_ROOT / "data" / "groq_verification_results.json"

os.environ.setdefault("PROVENANCE_DATA_DIR", str(STORE_DIR))
sys.path.insert(0, str(PROJECT_ROOT))

shutil.rmtree(STORE_DIR, ignore_errors=True)

from app import app  # noqa: E402
from detection import LABELS  # noqa: E402


SAMPLES = {
    "ai_disclosure": (
        "As an AI language model, I do not have personal memories, lived "
        "experience, or genuine emotions. This passage was generated to "
        "demonstrate synthetic writing. Furthermore, it is important to note "
        "that responsible deployment of artificial intelligence requires "
        "stakeholders to consider ethical implications across various sectors."
    ),
    "clearly_human": (
        "ok so i finally tried that new ramen place downtown and honestly? "
        "underwhelming. the broth was fine but they put WAY too much sodium in "
        "it and i was thirsty for like three hours after. my friend got the "
        "spicy version and said it was better. probably won't go back unless "
        "someone drags me there"
    ),
    "formal_borderline": (
        "The relationship between monetary policy and asset price inflation has "
        "been extensively studied in the literature. Central banks face a "
        "fundamental tension between their mandate for price stability and the "
        "unintended consequences of prolonged low interest rates on equity and "
        "real estate valuations."
    ),
}


def post_json(client, path, payload, ip_address):
    return client.post(path, json=payload, environ_base={"REMOTE_ADDR": ip_address})


def main() -> None:
    results = {
        "groq_key_present": bool(os.getenv("GROQ_API_KEY")),
        "health": None,
        "submissions": {},
        "labels_seen": [],
        "semantic_sources_seen": [],
        "appeal": None,
        "appeals_queue_count": None,
        "log_entry_count": None,
        "log_event_types": [],
        "rate_limit_status_codes": [],
        "checks": {},
    }

    with app.test_client() as client:
        health = client.get("/health")
        results["health"] = {"status_code": health.status_code, "body": health.get_json()}

        first_content_id = None
        for name, text in SAMPLES.items():
            response = post_json(
                client,
                "/submit",
                {"creator_id": f"{name}-creator", "text": text},
                "127.0.3.10",
            )
            body = response.get_json()
            if first_content_id is None and response.status_code == 200:
                first_content_id = body["content_id"]

            signals = body.get("signals", {}) if isinstance(body, dict) else {}
            semantic = signals.get("semantic", {})
            results["submissions"][name] = {
                "status_code": response.status_code,
                "content_id": body.get("content_id") if isinstance(body, dict) else None,
                "attribution": body.get("attribution") if isinstance(body, dict) else None,
                "ai_probability": body.get("ai_probability") if isinstance(body, dict) else None,
                "confidence": body.get("confidence") if isinstance(body, dict) else None,
                "label_matches_catalog": body.get("label") in LABELS.values()
                if isinstance(body, dict)
                else False,
                "semantic_source": semantic.get("source"),
                "signal_scores": {key: value["score"] for key, value in signals.items()},
            }
            if response.status_code == 200:
                results["labels_seen"].append(body["attribution"])
                results["semantic_sources_seen"].append(semantic.get("source"))

        if first_content_id:
            appeal = post_json(
                client,
                "/appeal",
                {
                    "content_id": first_content_id,
                    "creator_reasoning": (
                        "I wrote this myself and can provide drafts plus notes if "
                        "a reviewer needs context."
                    ),
                },
                "127.0.3.10",
            )
            results["appeal"] = {"status_code": appeal.status_code, "body": appeal.get_json()}

        appeals = client.get("/appeals")
        results["appeals_queue_count"] = len((appeals.get_json() or {}).get("appeals", []))

        log = client.get("/log?limit=50")
        entries = (log.get_json() or {}).get("entries", [])
        results["log_entry_count"] = len(entries)
        results["log_event_types"] = sorted(set(entry.get("event_type") for entry in entries))

        for _ in range(12):
            response = post_json(
                client,
                "/submit",
                {"creator_id": "ratelimit-test"},
                "127.0.3.99",
            )
            results["rate_limit_status_codes"].append(response.status_code)

    results["labels_seen"] = sorted(set(results["labels_seen"]))
    results["semantic_sources_seen"] = sorted(set(results["semantic_sources_seen"]))
    results["checks"] = {
        "health_ok": results["health"]["status_code"] == 200
        and results["health"]["body"].get("status") == "ok",
        "all_submission_requests_ok": all(
            item["status_code"] == 200 for item in results["submissions"].values()
        ),
        "groq_used": "groq" in results["semantic_sources_seen"],
        "all_required_label_categories_seen": {"likely_ai", "likely_human", "uncertain"}.issubset(
            set(results["labels_seen"])
        ),
        "all_labels_match_catalog": all(
            item.get("label_matches_catalog") for item in results["submissions"].values()
        ),
        "appeal_under_review": bool(
            results["appeal"]
            and results["appeal"]["status_code"] == 200
            and results["appeal"]["body"].get("status") == "under_review"
        ),
        "appeal_in_queue": results["appeals_queue_count"] >= 1,
        "audit_has_submission_and_appeal": {
            "submission_classified",
            "appeal_received",
        }.issubset(set(results["log_event_types"])),
        "rate_limit_triggered": 429 in results["rate_limit_status_codes"],
    }

    RESULTS_PATH.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

