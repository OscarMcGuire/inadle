# inadle content pipeline

Offline, batch-only generation of the daily puzzles in `site/content.json`.

```
python3 stages.py facts     # 0. fact sheet per diagnosis (the fixed, cached input)
python3 stages.py bakeoff   # pick the case-writer model
python3 stages.py cases     # 1-2. write 3 candidate cases per diagnosis, grade, keep the best
python3 stages.py explain   # 3. explanations for the kept cases (cheap tier)
python3 stages.py tiles     # 4. Groups tiles + tile check
python3 stages.py duels     # 5. Duel rounds + blind check
python3 stages.py build     # assemble site/content.json
```

Every request goes through `orb.run_batch()`: OpenRouter Batch API, results cached on disk by
hash of (model, request), pending batch IDs saved so a crashed run resumes instead of re-paying.
Spend is logged to `data/ledger.jsonl`. The key is read from `../.env` (`OPENROUTER_API_KEY`).

## Principles and how each is applied

| Principle | Where |
|---|---|
| Batch, not realtime | All stages use `/api/v1/batches` (about half of list price). Content is pre-baked; nothing runs at play time. |
| Match model to task difficulty | Hardest creative stage (cases) gets the bake-off winner; fact sheets get the strongest batch model on the medical index; explanations, tiles and duels use the cheap tier once the answer is fixed. See `models.py`. |
| Grade with a cheaper, different model | `pick_grader()` takes the cheapest grader whose family differs from the generator's. |
| Grade by solving, not just by rubric | The grader gets the clues without the answer and must name the diagnosis from the list of 134. A case ships only if the blind solve matches, it is not ambiguous, and accuracy and no-giveaway score at least 4/5. A blind solve after 2 clues marks the case as too easy. |
| Cache the fixed inputs | System message = stage instructions (identical across a stage); user message starts with the diagnosis fact sheet (identical across a diagnosis's variants). Only the task line varies. |

We do not have the DSM-5-TR text, so stage 0 writes a short fact sheet per diagnosis in the
model's own words, has it checked by a different family, and regenerates the flagged ones with
the reviewer's notes. Every later stage reads that sheet.
