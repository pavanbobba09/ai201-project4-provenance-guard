# Portfolio Walkthrough Script

Use this as a short two-minute recording outline.

1. Show the repo files: `planning.md`, `app.py`, `detection.py`, `README.md`, and `data/audit_log.jsonl`.
2. Open `planning.md` and point out the architecture diagram, the three detection signals, the cautious AI threshold, and the appeal flow.
3. Start the server:

```bash
source .venv/bin/activate
python app.py
```

4. Submit the AI-like sample and show the `likely_ai` label with individual signal scores.
5. Submit the human-like sample and show the `likely_human` label.
6. Submit a borderline sample and show the `uncertain` label.
7. Use the AI-like `content_id` to call `POST /appeal`, then show the status changing to `under_review`.
8. Open `GET /log` and point out the structured classification and appeal entries.
9. Mention that `/submit` is rate-limited at `10 per minute;100 per day`, and that the smoke test shows `429` after the tenth rapid request.

Close by explaining the main design decision: the system avoids overclaiming by using an uncertain middle range and giving creators an appeal path.

