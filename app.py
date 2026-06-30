import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
from uuid import uuid4

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from detection import run_pipeline


load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("PROVENANCE_DATA_DIR", BASE_DIR / "data"))
CONTENTS_PATH = DATA_DIR / "contents.json"
AUDIT_LOG_PATH = DATA_DIR / "audit_log.jsonl"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_contents() -> Dict[str, Any]:
    ensure_data_dir()
    if not CONTENTS_PATH.exists():
        return {}
    with CONTENTS_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def save_contents(contents: Dict[str, Any]) -> None:
    ensure_data_dir()
    with CONTENTS_PATH.open("w", encoding="utf-8") as handle:
        json.dump(contents, handle, indent=2, sort_keys=True)
        handle.write("\n")


def append_audit_log(entry: Dict[str, Any]) -> None:
    ensure_data_dir()
    with AUDIT_LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")


def read_audit_log(limit: int = 20) -> List[Dict[str, Any]]:
    ensure_data_dir()
    if not AUDIT_LOG_PATH.exists():
        return []
    with AUDIT_LOG_PATH.open("r", encoding="utf-8") as handle:
        entries = [json.loads(line) for line in handle if line.strip()]
    return entries[-limit:]


def signal_score_summary(signals: Dict[str, Any]) -> Dict[str, float]:
    return {name: details["score"] for name, details in signals.items()}


def create_app() -> Flask:
    app = Flask(__name__)

    limiter = Limiter(
        get_remote_address,
        app=app,
        default_limits=[],
        storage_uri=os.getenv("RATELIMIT_STORAGE_URI", "memory://"),
    )

    @app.errorhandler(429)
    def ratelimit_handler(error: Any):
        return (
            jsonify(
                {
                    "error": "rate_limit_exceeded",
                    "message": "Too many submissions. Please wait before trying again.",
                    "details": str(error.description),
                }
            ),
            429,
        )

    @app.get("/")
    def index():
        return jsonify(
            {
                "service": "Provenance Guard",
                "status": "ok",
                "endpoints": {
                    "health": "GET /health",
                    "submit": "POST /submit",
                    "appeal": "POST /appeal",
                    "log": "GET /log",
                    "appeals": "GET /appeals",
                },
            }
        )

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.post("/submit")
    @limiter.limit(os.getenv("SUBMIT_RATE_LIMIT", "10 per minute;100 per day"))
    def submit():
        payload = request.get_json(silent=True) or {}
        text = str(payload.get("text", "")).strip()
        creator_id = str(payload.get("creator_id", "")).strip()

        if not text:
            return jsonify({"error": "text is required"}), 400
        if not creator_id:
            return jsonify({"error": "creator_id is required"}), 400

        content_id = str(uuid4())
        result = run_pipeline(text)
        timestamp = utc_now()

        content_record = {
            "content_id": content_id,
            "creator_id": creator_id,
            "text": text,
            "status": "classified",
            "created_at": timestamp,
            "updated_at": timestamp,
            "appeals": [],
            "decision": {
                "attribution": result["attribution"],
                "ai_probability": result["ai_probability"],
                "confidence": result["confidence"],
                "label": result["label"],
                "signals": result["signals"],
                "weights": result["weights"],
                "thresholds": result["thresholds"],
            },
        }

        contents = load_contents()
        contents[content_id] = content_record
        save_contents(contents)

        log_entry = {
            "event_type": "submission_classified",
            "timestamp": timestamp,
            "content_id": content_id,
            "creator_id": creator_id,
            "status": "classified",
            "attribution": result["attribution"],
            "ai_probability": result["ai_probability"],
            "confidence": result["confidence"],
            "signal_scores": signal_score_summary(result["signals"]),
            "signals": result["signals"],
            "text_preview": text[:120],
        }
        append_audit_log(log_entry)

        return jsonify(
            {
                "content_id": content_id,
                "creator_id": creator_id,
                "status": "classified",
                "attribution": result["attribution"],
                "ai_probability": result["ai_probability"],
                "confidence": result["confidence"],
                "label": result["label"],
                "signals": result["signals"],
            }
        )

    @app.post("/appeal")
    def appeal():
        payload = request.get_json(silent=True) or {}
        content_id = str(payload.get("content_id", "")).strip()
        creator_reasoning = str(payload.get("creator_reasoning", "")).strip()

        if not content_id:
            return jsonify({"error": "content_id is required"}), 400
        if not creator_reasoning:
            return jsonify({"error": "creator_reasoning is required"}), 400

        contents = load_contents()
        if content_id not in contents:
            return jsonify({"error": "content_id not found"}), 404

        timestamp = utc_now()
        record = contents[content_id]
        appeal_record = {
            "appeal_id": str(uuid4()),
            "created_at": timestamp,
            "creator_reasoning": creator_reasoning,
        }
        record["appeals"].append(appeal_record)
        record["status"] = "under_review"
        record["updated_at"] = timestamp
        contents[content_id] = record
        save_contents(contents)

        decision = record["decision"]
        log_entry = {
            "event_type": "appeal_received",
            "timestamp": timestamp,
            "content_id": content_id,
            "creator_id": record["creator_id"],
            "status": "under_review",
            "appeal_reasoning": creator_reasoning,
            "original_attribution": decision["attribution"],
            "original_ai_probability": decision["ai_probability"],
            "original_confidence": decision["confidence"],
            "signal_scores": signal_score_summary(decision["signals"]),
        }
        append_audit_log(log_entry)

        return jsonify(
            {
                "content_id": content_id,
                "status": "under_review",
                "appeal_received": True,
                "message": "Your appeal was received and the content is now under review.",
            }
        )

    @app.get("/appeals")
    def appeals_queue():
        contents = load_contents()
        under_review = [
            {
                "content_id": record["content_id"],
                "creator_id": record["creator_id"],
                "status": record["status"],
                "decision": record["decision"],
                "appeals": record["appeals"],
            }
            for record in contents.values()
            if record.get("status") == "under_review"
        ]
        return jsonify({"appeals": under_review})

    @app.get("/log")
    def log():
        raw_limit = request.args.get("limit", "20")
        try:
            limit = max(1, min(int(raw_limit), 100))
        except ValueError:
            limit = 20
        return jsonify({"entries": read_audit_log(limit)})

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=True)
