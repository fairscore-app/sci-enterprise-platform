# FairScore Language Optimizer — Improvement Backlog

## CodeBERT Training Feedback Loop

### 1. Log Tier 1 matches as training data
Every function the rule engine classifies with ≥85% confidence is a reliable labeled example.
Append `(code, category, target_language, energy_saving)` to `/app/data/training_feedback.jsonl`
so examples survive container restarts (needs a volume mount).

### 2. Admin Claude labeling endpoint
A protected endpoint (admin-only, behind JWT or admin UUID) that runs Claude on submitted code
and logs its classifications to `training_feedback.jsonl`. Claude acts as the expert annotator
for hard cases that CodeBERT rejects at low confidence — highest-quality labels for the patterns
CodeBERT is weakest on.

### 3. Retrain script
A script (`scripts/retrain_from_feedback.py`) that:
- Reads `training_data.py` (original SLE'17 examples) + `training_feedback.jsonl` (collected from traffic + Claude)
- Retrains the SVM on the combined dataset
- Saves a new `.pkl` file — container hot-reloads it
- Triggered manually when enough examples accumulate (suggested threshold: 100 new examples)

### 4. The feedback loop
```
CodeBERT can't classify → Claude labels it (admin endpoint) → training_feedback.jsonl →
retrain → CodeBERT learns it → next similar function needs no Claude call
```
Over time CodeBERT covers more patterns without any API cost.

---

## Other CodeBERT Improvements

### 5. Ensemble rule engine + CodeBERT signals
Rule engine and CodeBERT currently run independently. If both agree on a category
(even at sub-threshold confidence individually), combine their scores with a weighted sum.
Example: rule engine 78% + CodeBERT 60% on same category → combined ~82% → passes threshold.
No new data or retraining required — code-only change.

### 6. Per-category confidence thresholds
Currently a flat 65% cutoff for all categories. Some categories (e.g. `trivial → keep`)
are reliably correct at 55%. Others need higher confidence. Set per-category thresholds
based on observed precision from logs.

---

## Cost & Abuse Protection

### 7. Code size cap
Reject files over X lines before they hit the pipeline. Biggest lever for controlling
token cost if Claude is ever re-enabled. A few lines in the backend.

### 8. Daily IP limit
Flask-Limiter already in place. Add `200 per day` rule alongside the existing `5 per minute`
rate limit for the language optimizer endpoint.

### 9. Login wall (long-term)
Full account system — requires database, registration, password hashing, JWT session management,
login UI. Unlocks per-user quotas, usage history, and the admin Claude labeling endpoint.
Prerequisite for most monetization options.
