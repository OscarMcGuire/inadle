"""Prompts and JSON schemas for each stage.

Layout rule for prompt caching: the system message holds the stage
instructions (identical for every request in a stage), and the user message
starts with the diagnosis fact sheet (identical for every request about that
diagnosis). Only the short task line at the end varies.
"""


def obj(props, req=None):
    return {"type": "object", "properties": props, "required": req or list(props), "additionalProperties": False}


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}


def arr(x, mn=None, mx=None):
    a = {"type": "array", "items": x}
    return a


# ---------- Stage 0: fact sheets (the fixed, cached input) ----------
FACT_SYS = """You write compact clinical reference sheets on DSM-5-TR diagnoses for a medical-student quiz game.
Write in your own words. Do not quote the DSM verbatim. Be accurate: thresholds, durations, onset ages, exclusions.
Return JSON only."""
FACT_SCHEMA = obj({
    "summary": S,
    "core_criteria": arr(obj({"label": S, "detail": S})),
    "thresholds": S,
    "exclusions": S,
    "typical_presentation": S,
    "differentials": arr(obj({"name": S, "discriminator": S})),
})


def fact_user(dx):
    return f"""Diagnosis: {dx['name']} (ICD-10-CM {dx['code']}; chapter: {dx['category']}).
Write the sheet:
- summary: 1-2 sentences.
- core_criteria: 4-8 items, each a short label (max 6 words) and a one-sentence detail.
- thresholds: required counts, durations, onset age rules, in one or two sentences.
- exclusions: what must be ruled out.
- typical_presentation: who presents and how, including common real-world details.
- differentials: the 3-4 diagnoses most often confused with it, each with the single most useful discriminator."""


FACT_CHECK_SYS = """You are a psychiatrist checking a quiz-game reference sheet against DSM-5-TR.
Flag only factual errors that matter (wrong threshold, duration, onset rule, exclusion, or a criterion that does not belong). Ignore style.
Return JSON only."""
FACT_CHECK_SCHEMA = obj({"errors": arr(obj({"field": S, "problem": S, "fix": S})), "ok": B})


FLAG_SYS = """A reviewer flagged a possible error in a quiz-game reference sheet on a DSM-5-TR diagnosis.
Decide if the flag is correct according to DSM-5-TR. Reviewers are often wrong; say correct only if you are confident.
Return JSON only."""
FLAG_SCHEMA = obj({"correct": B, "why": S})


def flag_user(dxname, err):
    return f"""Diagnosis: {dxname}\nFlagged field: {err['field']}\nClaimed problem: {err['problem']}\nProposed fix: {err['fix']}"""


def sheet_text(dx, sheet):
    crit = "\n".join(f"- {c['label']}: {c['detail']}" for c in sheet["core_criteria"])
    diffs = "\n".join(f"- {d['name']}: {d['discriminator']}" for d in sheet["differentials"])
    return f"""REFERENCE SHEET: {dx['name']} ({dx['category']})
Summary: {sheet['summary']}
Core criteria:
{crit}
Thresholds: {sheet['thresholds']}
Exclusions: {sheet['exclusions']}
Typical presentation: {sheet['typical_presentation']}
Differentials:
{diffs}"""


# ---------- Stage 1: daily case ----------
CASE_SYS = """You write cases for a daily diagnosis guessing game (like Wordle) for psychology and medical students.
The player sees six clues one at a time and guesses the DSM-5-TR diagnosis after each.

Rules:
- Exactly 6 clues. Each clue is one line, 10-20 words, telegraphic clinical style (fragments and semicolons are fine).
- Follow this arc:
  1. The patient's own words in quotes, plus age, sex and job or role. A common, vague complaint.
  2. What someone else reports (employer, partner, parent, roommate) and the timeline. Points several ways.
  3. More history or circumstances, including one plausible red herring. Still fits several diagnoses.
  4. What the clinician observes or finds at the bedside: the first core criterion.
  5. A second core criterion, observed or tested.
  6. Objective results, duration or history that rules out the strongest alternative and settles it.
- Difficulty: a well-read student should not be confident before clue 4. Clues 1-3 must each fit at least four diagnoses from at least two DSM chapters.
- Never name the diagnosis, its chapter, or a term that gives it away (for example no "panic attack" for panic disorder, no "binge" for binge-eating disorder). Show the features through what people say, do and what tests show.
- Every clue must be clinically consistent with the reference sheet, and the case must meet the thresholds and exclusions.
- Include at least one clue that rules out the strongest differential.
- Vary age, sex, setting and culture. Concrete, specific, believable details. No names.
- clue_criteria: for each clue, the reference-sheet criterion label it supports, or "context".
Return JSON only."""
CASE_SCHEMA = obj({"clues": arr(S), "clue_criteria": arr(S), "ruled_out": S})


def case_task(variant):
    return case_user("", variant).strip()


def case_user(sheet_txt, variant):
    seeds = ["an adult in a work setting", "an older adult", "a child or teenager seen with a parent",
             "a young adult at university", "someone seen in an emergency department", "someone seen in primary care",
             "a person referred by a court, employer or school", "a parent or carer of young children"]
    return f"""{sheet_txt}

Task: write one case for this diagnosis. Patient: {seeds[variant % len(seeds)]} (if that makes no sense for this diagnosis, pick a realistic patient instead)."""


# ---------- Stage 2: grading (blind solve + rubric) ----------
GRADE_SYS = """You play a daily diagnosis guessing game. You see only the clues revealed so far, not the answer.
Give your single best DSM-5-TR diagnosis for these clues, using the exact name from the list, and whether a second diagnosis fits them about as well (ambiguous).
Return JSON only."""
GRADE_SCHEMA = obj({"guess": S, "runner_up": S, "ambiguous": B})


def grade_user(names, clues):
    cl = "\n".join(f"{i+1}. {c}" for i, c in enumerate(clues))
    return f"""Diagnosis list:\n{names}\n\nClues revealed so far:\n{cl}"""


AUDIT_SYS = """You audit a case written for a diagnosis guessing game, against a reference sheet. The answer is given.
Score each 1-5:
- accuracy: every clue is clinically correct for this diagnosis, thresholds and exclusions are met.
- progression: clue 1 is broad and fits several diagnoses, clues sharpen steadily, clue 6 clinches it.
- no_giveaway: no clue names the diagnosis or uses a give-away term.
- realism: reads like a real patient, specific and believable.
List concrete problems (empty list if none). Return JSON only."""
AUDIT_SCHEMA = obj({"accuracy": I, "progression": I, "no_giveaway": I, "realism": I, "problems": arr(S)})


def audit_user(sheet_txt, clues):
    cl = "\n".join(f"{i+1}. {c}" for i, c in enumerate(clues))
    return f"""{sheet_txt}\n\nCase clues:\n{cl}"""


# ---------- Stage 3: explanation backfill (cheap tier) ----------
EXPLAIN_SYS = """You write the short explanation shown after a player finishes a diagnosis guessing game case.
The answer and the case are fixed; explain them, do not change them.
- why: 2-3 plain sentences on why the case fits the diagnosis and why the main alternative fits less well.
- clues: for each of the six clues, one short sentence (max 20 words) saying what it tells you. Context-only clues: say what they rule in or out.
- key: one sentence, the single thing to remember about this diagnosis.
Return JSON only."""
EXPLAIN_SCHEMA = obj({"why": S, "clues": arr(S), "key": S})


def explain_user(sheet_txt, clues, ruled_out):
    cl = "\n".join(f"{i+1}. {c}" for i, c in enumerate(clues))
    return f"""{sheet_txt}\n\nCase clues:\n{cl}\nMain alternative ruled out: {ruled_out}"""


# ---------- Stage 4: criterions tiles ----------
TILES_SYS = """You write tiles for a Connections-style puzzle: players sort 16 tiles into 4 DSM-5-TR diagnoses.
For the diagnosis given, write 8 tiles. Each tile is 2-6 words in sentence case (capitalise only the first word and proper nouns), a concrete feature, criterion or typical detail.
Each tile must point to THIS diagnosis more than any other in its chapter, but must not name the diagnosis or use its key word.
Mix easy and hard tiles. Return JSON only."""
TILES_SCHEMA = obj({"tiles": arr(S)})

TILECHECK_SYS = """You check tiles for a Connections-style DSM-5-TR puzzle. For each tile, decide:
- fits: true if the tile is accurate for the stated diagnosis.
- giveaway: true if it names the diagnosis or its obvious key word.
- confusable_with: another diagnosis on the list it fits equally well, or "" if none.
Return JSON only."""
TILECHECK_SCHEMA = obj({"tiles": arr(obj({"tile": S, "fits": B, "giveaway": B, "confusable_with": S}))})


def tilecheck_user(dxname, others, tiles):
    t = "\n".join(f"- {x}" for x in tiles)
    return f"""Diagnosis: {dxname}\nOther diagnoses in the game:\n{others}\n\nTiles:\n{t}"""


# ---------- Stage 5: differential duel ----------
DUEL_SYS = """You write rounds for a "differential duel": the player reads a short vignette and picks which of two similar DSM-5-TR diagnoses fits better.
- vignette: 45-80 words, one patient, concrete. No personal names: use age and role ("a 24-year-old nurse"). It must clearly meet the correct diagnosis and include the detail that excludes the other one. Never name either diagnosis or a give-away term.
- discriminator: one sentence (max 25 words) naming the detail that settles it.
Return JSON only."""
DUEL_SCHEMA = obj({"vignette": S, "discriminator": S})


def duel_user(sheet_txt, other):
    return f"""{sheet_txt}\n\nCorrect answer: the diagnosis on the reference sheet. Distractor: {other}.\nWrite the round."""


DUELCHECK_SYS = """Read the vignette and pick which of the two diagnoses fits better. Then say if the call is clear-cut.
Return JSON only."""
DUELCHECK_SCHEMA = obj({"choice": S, "clear": B})
