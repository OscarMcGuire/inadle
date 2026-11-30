"""Measure at which clue a blind solver (seeing only clues 1..k) gets dsmdle's real case vs ours.
One-off measurement, run sync because it is tiny."""
import json, random, sys
sys.argv = ["x"]
import orb, stages
from models import GLM, DS41
ref = json.load(open("/Users/oscarmcguire/Documents/dsmdle-recon/spoilers/daily-case.json"))
v0 = json.load(open("../data/cases.json"))
cases = {"dsmdle": {"dx": ref["answer"]["id"], "clues": ref["clues_en"]}}
cases.update({c["id"]: c for c in random.Random(1).sample(list(v0.values()), 15)})
for grader in (GLM, DS41):
    blind = orb.run_batch("calibrate2", grader["slug"], stages.solve_items(cases), sync=True, provider=grader.get("provider"))
    res = {cid: stages.solve_clue(blind, cid, c["dx"])[0] for cid, c in cases.items()}
    ours = [v for k, v in res.items() if k != "dsmdle" and v]
    print(grader["slug"], "| dsmdle:", res["dsmdle"], "| v0 mean:", round(sum(ours) / len(ours), 2), "| v0:", sorted(ours))
