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

## Findings (30 Nov 2026)

**Bake-off** (12 diagnoses × 2 cases per model, graded by the cheapest other-family model):

| model | valid | pass | solved by clue 2 | batch | note |
|---|---|---|---|---|---|
| anthropic/claude-haiku-5.5 | 24/24 | 22 | 14 | yes | **case writer**: fewest give-aways |
| deepseek/deepseek-v4-flash-0731 | 24/24 | 21 | 16 | yes | cheapest reliable writer |
| deepseek/deepseek-v4.1-flash | 23/24 | 22 | 19 | yes | reasoning runs away on checks unless `reasoning: low` |
| xiaomi/mimo-v2.6-flash | 23/24 | 22 | 17 | no | no batch variant |
| z-ai/glm-5.3-flash | 10/24 | 10 | 6 | yes* | weak writer, good cheap grader/solver. *batch fails on Together; pin DeepInfra / Sail Research |
| tencent/hy4 | 0/24 | – | – | no | spent the whole 8k budget reasoning, empty output |

Rubric scores from the grader sat at ~5/5 for everyone, so they don't separate models. The useful
signal is the **blind solve**: how early a solver that sees only clues 1..k names the answer.

**Difficulty calibration** (`calibrate.py`): the same GLM solver first gets dsmdle's real case at
**clue 4**. v0 cases had median 3 (7/15 by clue 2). The full run uses a dsmdle-style clue arc
(own words → collateral → red herring → two bedside criteria → rule-out) and picks the draft whose
solve clue is 4-6, nearest 4.5. Grading asks for each prefix separately: when shown all six clues
at once, solvers "guessed" the answer at clue 1 using later clues.

**Gotchas:** reasoning tokens count against `max_tokens`, and an empty or truncated output must
count as missing, not as "no problems found".

**Fact-sheet re-check (30 Nov, later):** GLM checked all 134 sheets (none missing) and flagged 58
possible errors on 44. GLM's flags include confident mistakes (e.g. adding an age-18 rule to
exhibitionistic disorder), and Haiku will apply a wrong flag if told to. So a third family
(DeepSeek v4-0731) votes on each flag; 42/58 were confirmed and only those went to Haiku, which is
also told to reject flags it isn't sure of. 50 sheets changed; all 49 live cases built on them
still pass a re-audit against the corrected sheets.

**Prompt caching, measured (from per-request usage in `data/cache/`):**

| stage (model) | input tokens served from cache |
|---|---|
| blind solver, 6 prefixes per case (GLM) | 83% |
| audits (GLM) | 50% |
| explanations / tiles / duels (GLM, DeepSeek) | 17-28% |
| case writing, before cache_control (Haiku) | 2% |
| case writing, with cache_control (Haiku, batch test) | 5 of 6 requests hit; 2,037-2,187 of ~2,100-2,250 tokens cached |

DeepSeek and GLM cache shared prefixes automatically, so putting fixed text first (stage instructions,
then the 134-name diagnosis list or the fact sheet) is enough. Anthropic needs explicit
`cache_control` breakpoints: `orb.body(..., prefix=sheet)` puts them on the system prompt and the fact
sheet, and Anthropic's batch endpoint honours them (`pipeline/cachetest.py`). The live cases were written
before this change; any regeneration from now on gets the cached rate.

**Bake-off round 2 (1 Dec, `data/bakeoff2.json`)**: current dsmdle-style prompt, prefix-only solver,
cache_control on. Adds `~deepseek/deepseek-flash-latest`, which OpenRouter serves as
`deepseek/deepseek-v4.1-flash-1017` (a newer snapshot than the `v4.1-flash` tested in round 1; batch only
works pinned to Sail Research, as Together rejects batches). HY4 not re-run (empty output on 24/24 in round 1).

| model | valid | solved at clue 4-6 | median solve clue | ambiguous | pass |
|---|---|---|---|---|---|
| anthropic/claude-haiku-5.5 | 22 | **8** | **3** | 7 | 14 |
| deepseek/deepseek-v4.1-flash-1017 (flash-latest) | 21 | 7 | 2 | **0** | **20** |
| deepseek/deepseek-v4.1-flash | 21 | 6 | 2 | 2 | 19 |
| deepseek/deepseek-v4-flash-0731 | 22 | 5 | 2 | 2 | 18 |
| xiaomi/mimo-v2.6-flash | 22 | 4 | 2 | 3 | 19 |
| z-ai/glm-5.3-flash | 1 | 0 | - | - | 1 |

Haiku stays the case writer: it writes the most dsmdle-like difficulty, and drafting 3 per diagnosis and
keeping the best absorbs its higher ambiguity (production median solve clue: 4). flash-latest is the
cheaper fallback with the cleanest output.

**Shipped content (1 Dec)**: all live cases were regenerated with cache_control prompts and the corrected
fact sheets: 402 Haiku drafts for $0.39, 307 passed, 126/134 diagnoses, picked median solve clue 4;
clue-1 solves dropped, 114 cases live.

**HY4 retest (1 Dec, `pipeline/hy4_retest.py`)**: HY4 ignores `reasoning.effort` and `reasoning.max_tokens`
and reasons until `max_tokens` with empty output. With `reasoning: {enabled: false}` it works, and on the
round-2 setup it is the best case writer measured: 22/24 valid, 8 solved at clue 4-6 (tied with Haiku),
median solve clue 3 (tied), 1 ambiguous (Haiku 7), 21 pass (best). It has no batch variant, so it runs sync
at list price, but its outputs are short (467 vs 3,686 tokens per case): about $1.60 per 1,000 passing cases
vs about $1.66 for Haiku on batch with caching. Production stays on Haiku via batch (the batch principle);
HY4 with reasoning off is the drop-in alternative for quality, at the same cost per usable case.

**Cache rates for the run that produced the live content (1 Dec regen)**: case writing (Haiku, cache_control)
75% of 1.01M input tokens; blind solver (GLM) 87%; audit (GLM) 62%; explanations (GLM) 26%.

**Final case-writer setup (1 Dec, shipped)**: two writers, graded by GLM (a third family), best draft per
diagnosis ships. Production numbers:

| writer | drafts graded | pass | ambiguous | cost | per 1k passing | per 1k passing at clue 4-6 |
|---|---|---|---|---|---|---|
| Haiku 5.5, 3/dx, batch + cache_control | 397 | 77% | 70 | $0.39 | **$1.27** | **$3.31** |
| HY4, 1/dx, sync, reasoning off | 95 (of 133; 38 invalid) | 87% | 10 | $0.27 | $3.23 | $9.24 |

At scale Haiku on batch is ~2.6x cheaper per usable case, so it is the primary writer; HY4's single
draft wins 21 diagnoses outright (cleaner, less ambiguous) and lifts the live set from 114 to 122 cases
(129/134 diagnoses; 86 solved at clue 4-6). The bake-off's per-case cost estimate for HY4 was optimistic
(small sample, no invalid outputs).

Stage -> model, and why:
| stage | model | why |
|---|---|---|
| fact sheets | Haiku 5.5 (batch) | foundation; strongest batch model on the medical index |
| fact check | GLM-5.3-flash (batch), DeepSeek v4-0731 tie-break | cheap, cross-family; GLM alone makes confident false flags |
| cases | Haiku 5.5 x3 (batch, cached) + HY4 x1 (sync) | hardest stage; measured best difficulty and cost per usable case |
| grading (prefix solve + audit) | GLM-5.3-flash (batch) | cheapest, different family from both writers |
| explanations | GLM-5.3-flash (batch) | answer fixed; cheap tier |
| Groups tiles, Duel rounds | DeepSeek v4.1-flash (batch), checked by GLM | cheap tier; tiles merged with Haiku's |

**HY4 and caching (measured, testing paused 1 Dec at Oscar's request)**: HY4's production drafts got 6% of
input tokens from cache. That is mostly structural: HY4 writes one draft per diagnosis, so the only prefix
shared across its requests is the system prompt (about half of each prompt). Its caching is implicit and
per provider (Tencent and Together serve it and keep separate caches), and it isn't controllable with
cache_control. A follow-up (pin to Tencent, which costs half as much as Together, cap output at 1,200 tokens
because valid answers are 280-470 tokens and runaways burned most of HY4's spend, warm the cache before fanning
out) is drafted but uncommitted and untested. HY4 contributes 21 of 122 live cases; every other stage's cache
rate is in the tables above.

**HY4 dropped (1 Dec, Oscar's call)**: case writing is Haiku-only again (3 drafts per diagnosis, batch,
cache_control: 75% of input cached). Live: 114 cases, 126/134 diagnoses, rebuilt from cached drafts and
grades with no new model calls. The drafted HY4 follow-up (provider pin, output cap) stays in the code for a
future retry and is inactive while `case2` is unset.

**Tiles and duels, sheet-first (1 Dec)**: the fact sheet now leads the system message for both DeepSeek stages, so tiles (run first) and duels share one cached prefix per diagnosis. Before: tiles 0%, duels 47%.

| stage | requests | input from cache |
|---|---|---|
| Groups tiles (DeepSeek v4.1, sheet-first) | 134 | 0% of 120,540 |
| Duel rounds (DeepSeek v4.1, sheet-first) | 236 | 74% of 219,415 |
    tiles: 105/134 diagnoses with >=4 usable tiles, 1109 tiles
    duels: 236 pairs, 235 passed
