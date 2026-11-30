"""HY4 retest on round-2 settings, with reasoning effort low (round 1 burned 8k tokens reasoning, empty output).
Sync: HY4 has no batch variant on OpenRouter."""
import sys, json; sys.argv = ["x"]
import orb, prompts as P, stages
from stages import BAKE_DX, grade_cases, passes, score, sheet, valid_case, save
slug = "tencent/hy4"
def b(d, v):
    x = orb.body(P.CASE_SYS, P.case_task(v), P.CASE_SCHEMA, 4000, prefix=sheet(d))
    x["reasoning"] = {"enabled": False}   # HY4 ignores effort/max caps and reasons until max_tokens; only "off" works
    return x
items = [(f"{d}-{v}", b(d, v)) for d in BAKE_DX for v in (0, 1)]
res = orb.run_batch("bake-case-hy4-off", slug, items, sync=True)
cases = {cid: {"dx": int(cid.split("-")[0]), **c} for cid, c in res.items() if valid_case(c)}
gr = grade_cases("bake-grade-hy4-off", slug, cases)
vals = list(gr.values())
row = {"model": slug + " (reasoning off, sync)", "valid": len(vals), "of": 24,
       "in_target_4_6": sum(4 <= v["solve_clue"] <= 6 for v in vals),
       "solve_clue_median": sorted(v["solve_clue"] for v in vals)[len(vals) // 2] if vals else None,
       "ambiguous": sum(v["ambiguous"] for v in vals), "pass": sum(passes(v) for v in vals)}
b2 = json.load(open("../data/bakeoff2.json")); b2["report"].append(row); b2["detail"][slug] = {"cases": res, "grades": gr}
save("bakeoff2", b2)
print("RESULT", row)
