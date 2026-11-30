"""Does Anthropic's batch endpoint honour cache_control? 2 diagnoses x 3 variants, one batch."""
import sys; sys.argv = ["x"]
import orb, prompts as P, stages
items = [(f"ct{d}-{v}", orb.body(P.CASE_SYS, P.case_task(v + d) + " (cache test)", P.CASE_SCHEMA, 8000, prefix=stages.sheet(d)))
         for d in (20, 74) for v in range(3)]
orb.run_batch("cachetest", "anthropic/claude-haiku-5.5", items, poll=15)
import json, glob
for cid, b in items:
    u = json.load(open(orb.CACHE / f"{orb._h('anthropic/claude-haiku-5.5', b)}.json"))["usage"]
    print(cid, u.get("prompt_tokens"), u.get("prompt_tokens_details"))
