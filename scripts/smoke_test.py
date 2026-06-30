import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import AUDIT_LOG_PATH, CONTENTS_PATH, app  # noqa: E402


SAMPLES = {
    "clearly_ai": (
        "Artificial intelligence represents a transformative paradigm shift in modern "
        "society. It is important to note that while the benefits of AI are numerous, "
        "it is equally essential to consider the ethical implications. Furthermore, "
        "stakeholders across various sectors must collaborate to ensure responsible "
        "deployment."
    ),
    "clearly_human": (
        "ok so i finally tried that new ramen place downtown and honestly? "
        "underwhelming. the broth was fine but they put WAY too much sodium in it "
        "and i was thirsty for like three hours after. my friend got the spicy "
        "version and said it was better. probably won't go back unless someone drags "
        "me there"
    ),
    "formal_borderline": (
        "The relationship between monetary policy and asset price inflation has been "
        "extensively studied in the literature. Central banks face a fundamental "
        "tension between their mandate for price stability and the unintended "
        "consequences of prolonged low interest rates on equity and real estate "
        "valuations."
    ),
    "edited_ai_borderline": (
        "I've been thinking a lot about remote work lately. There are genuine "
        "tradeoffs - flexibility and no commute on one side, isolation and blurred "
        "work-life boundaries on the other. Studies show productivity varies widely "
        "by individual and role type."
    ),
}


def reset_data() -> None:
    for path in (AUDIT_LOG_PATH, CONTENTS_PATH):
        if path.exists():
            path.unlink()


def post_json(client, path, payload, ip_address="127.0.0.1"):
    return client.post(
        path,
        json=payload,
        environ_base={"REMOTE_ADDR": ip_address},
    )


def main() -> None:
    reset_data()
    results = {"submissions": {}, "appeal": None, "rate_limit_status_codes": [], "log": None}

    with app.test_client() as client:
        first_content_id = None
        for name, text in SAMPLES.items():
            response = post_json(
                client,
                "/submit",
                {"creator_id": f"{name}-creator", "text": text},
                ip_address="127.0.0.1",
            )
            body = response.get_json()
            results["submissions"][name] = {
                "status_code": response.status_code,
                "body": body,
            }
            if first_content_id is None:
                first_content_id = body["content_id"]

        appeal_response = post_json(
            client,
            "/appeal",
            {
                "content_id": first_content_id,
                "creator_reasoning": (
                    "I wrote this myself from personal research notes. The formal "
                    "style is intentional, and I can provide drafts if needed."
                ),
            },
            ip_address="127.0.0.1",
        )
        results["appeal"] = {
            "status_code": appeal_response.status_code,
            "body": appeal_response.get_json(),
        }

        for _ in range(12):
            response = post_json(
                client,
                "/submit",
                {
                    "creator_id": "ratelimit-test",
                    "text": "This is a test submission for rate limit testing purposes only.",
                },
                ip_address="10.10.10.10",
            )
            results["rate_limit_status_codes"].append(response.status_code)

        log_response = client.get("/log?limit=20")
        results["log"] = log_response.get_json()

    output_path = PROJECT_ROOT / "data" / "smoke_test_results.json"
    output_path.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
