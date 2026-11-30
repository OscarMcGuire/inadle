"""inadle content pipeline. Run stages in order: python3 stages.py facts | bakeoff | cases | explain | tiles | duels | build"""
import json, random, sys, pathlib, re
from concurrent.futures import ThreadPoolExecutor
import orb
import prompts as P
from models import MODELS, family

D = orb.ROOT / "data"
DX = json.loads((D / "diagnoses.json").read_text())
BYID = {d["id"]: d for d in DX}
NAMES = "\n".join(sorted(d["name"] for d in DX))


def load(name, default=None):
    p = D / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else default


def save(name, obj):
    (D / f"{name}.json").write_text(json.dumps(obj, indent=1, ensure_ascii=False))


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def run(stage, role, items, **kw):
    m = MODELS[role]
    return orb.run_batch(stage, m["slug"], items, provider=m.get("provider"), sync=m.get("sync", False), **kw)


# ---------- Stage 0 ----------
def facts():
    gen = run("facts", "facts", [(str(d["id"]), orb.body(P.FACT_SYS, P.fact_user(d), P.FACT_SCHEMA, 3000)) for d in DX])
    # retry anything truncated (reasoning tokens count against max_tokens) with a bigger cap
    miss = [d for d in DX if not gen.get(str(d["id"]))]
    if miss:
        gen.update(run("facts-retry", "facts", [(str(d["id"]), orb.body(P.FACT_SYS, P.fact_user(d), P.FACT_SCHEMA, 8000)) for d in miss]))
    chk = run("factcheck", "factcheck", [(k, orb.body(P.FACT_CHECK_SYS, P.sheet_text(BYID[int(k)], v), P.FACT_CHECK_SCHEMA, 8000, reasoning="low"))
                                        for k, v in gen.items() if v])
    flagged = {k: v["errors"] for k, v in chk.items() if v and v["errors"]}
    print(f"fact check: {len(flagged)}/{len(chk)} sheets flagged, {sum(v is None for v in chk.values())} checker outputs missing")
    # a third family votes on each flag; only agreed flags are fixed
    votes = run("factjudge", "factjudge", [(f"{k}_f{i}", orb.body(P.FLAG_SYS, P.flag_user(BYID[int(k)]["name"], e), P.FLAG_SCHEMA, 4000, reasoning="low"))
                                            for k, errs in flagged.items() for i, e in enumerate(errs)])
    bad = {}
    for k, errs in flagged.items():
        ok = [e for i, e in enumerate(errs) if (votes.get(f"{k}_f{i}") or {}).get("correct")]
        if ok:
            bad[k] = ok
    n_flags = sum(map(len, flagged.values()))
    print(f"flags confirmed by second checker: {sum(map(len, bad.values()))}/{n_flags}, sheets to fix: {len(bad)}")
    save("factflags", {"flagged": flagged, "votes": votes})
    fixes = run("factfix", "facts", [(k, orb.body(P.FACT_SYS, P.fact_user(BYID[int(k)]) + "\n\nA second reviewer flagged possible errors in an earlier draft. Reviewers are sometimes wrong. For each flag, apply it only if you are confident it is correct per DSM-5-TR; otherwise keep the original wording:\n" +
                                                  "\n".join(f"- {e['field']}: {e['problem']} -> {e['fix']}" for e in errs), P.FACT_SCHEMA, 3000))
                                       for k, errs in bad.items()])
    sheets = {k: (fixes.get(k) or v) for k, v in gen.items() if v}
    save("facts", sheets)
    save("factcheck", {k: chk[k] for k in chk})
    print("sheets:", len(sheets))


def sheet(dxid):
    return P.sheet_text(BYID[dxid], load("facts")[str(dxid)])


# ---------- grading helpers ----------
def pick_grader(gen_slug, role="grader"):
    """Cheapest grader from a different family than the generator."""
    for g in MODELS[role + "_pool"]:
        if family(g["slug"]) != family(gen_slug):
            return g
    raise RuntimeError("no cross-family grader")


def solve_items(cases):
    """One request per clue prefix, so the solver never sees later clues."""
    return [(f"{cid}_p{k}", orb.body(P.GRADE_SYS, P.grade_user(NAMES, c["clues"][:k]), P.GRADE_SCHEMA, 3000, reasoning="low"))
            for cid, c in cases.items() for k in range(1, 7)]


def solve_clue(blind, cid, dx):
    ans = norm(BYID[dx]["name"])
    gs = [blind.get(f"{cid}_p{k}") for k in range(1, 7)]
    if any(x is None for x in gs):
        return None, None
    hits = [norm(x["guess"]) == ans for x in gs]
    return next((k + 1 for k in range(6) if all(hits[k:])), 7), gs[-1]


def grade_cases(stage, gen_slug, cases):
    """cases: {cid: {dx, clues}}. Returns {cid: grade dict}."""
    g = pick_grader(gen_slug)
    blind = orb.run_batch(stage + "-solve", g["slug"], solve_items(cases), provider=g.get("provider"))
    audit = orb.run_batch(stage + "-audit", g["slug"], [(cid, orb.body(P.AUDIT_SYS, P.audit_user(sheet(c["dx"]), c["clues"]), P.AUDIT_SCHEMA, 5000, reasoning="low"))
                                                       for cid, c in cases.items()], provider=g.get("provider"))
    out = {}
    for cid, c in cases.items():
        solve, last = solve_clue(blind, cid, c["dx"])
        a = audit.get(cid)
        if solve is None or not a:
            continue
        out[cid] = {
            "grader": g["slug"],
            "solve_clue": solve,
            "solved": solve <= 6,
            "too_easy": solve <= TARGET_MIN - 1,
            "ambiguous": last["ambiguous"],
            "guess": last["guess"],
            **{k: a[k] for k in ("accuracy", "progression", "no_giveaway", "realism", "problems")},
        }
    return out


TARGET_MIN = 4   # dsmdle's case is first solved at clue 4 by the same blind solver (calibrate.py)


def score(gr):
    s = gr["accuracy"] + gr["progression"] + gr["no_giveaway"] + gr["realism"]
    return s + (4 if gr["solved"] else -8) - (2 if gr["too_easy"] else 0) - (2 if gr["ambiguous"] else 0)


def passes(gr):
    return gr["solved"] and not gr["ambiguous"] and min(gr["accuracy"], gr["no_giveaway"]) >= 4 and gr["progression"] >= 3


def valid_case(c):
    return c and isinstance(c.get("clues"), list) and len(c["clues"]) == 6 and all(isinstance(x, str) and x.strip() for x in c["clues"])


# ---------- Bake-off ----------
BAKE_DX = [20, 15, 74, 42, 12, 35, 59, 120, 82, 92, 46, 13]


def bakeoff(round2=0):
    rows = []
    def one(cand):
        items = [(f"{d}-{v}", orb.body(P.CASE_SYS, P.case_task(v), P.CASE_SCHEMA, 8000, prefix=sheet(d))) for d in BAKE_DX for v in (0, 1)]
        res = orb.run_batch("bake-case", cand["slug"], items, sync=cand.get("sync", False), provider=cand.get("provider"))
        cases = {cid: {"dx": int(cid.split("-")[0]), **c} for cid, c in res.items() if valid_case(c)}
        gr = grade_cases("bake-grade", cand["slug"], cases)
        return cand["slug"], res, gr
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(one, MODELS["candidates2" if round2 else "candidates"]))
    report = []
    for slug, res, gr in results:
        n = len(BAKE_DX) * 2
        vals = list(gr.values())
        report.append({
            "model": slug, "valid": len(vals), "of": n,
            "solved": sum(v["solved"] for v in vals), "too_easy": sum(v["too_easy"] for v in vals),
            "solve_clue_median": sorted(v["solve_clue"] for v in vals)[len(vals) // 2] if vals else None,
            "in_target_4_6": sum(4 <= v["solve_clue"] <= 6 for v in vals),
            "ambiguous": sum(v["ambiguous"] for v in vals), "pass": sum(passes(v) for v in vals),
            "mean_score": round(sum(score(v) for v in vals) / max(1, len(vals)), 2),
            "accuracy": round(sum(v["accuracy"] for v in vals) / max(1, len(vals)), 2),
            "grader": vals[0]["grader"] if vals else None,
        })
    save("bakeoff2" if round2 else "bakeoff", {"report": report, "detail": {slug: {"cases": res, "grades": gr} for slug, res, gr in results}})
    for r in sorted(report, key=lambda r: -r["mean_score"]):
        print(r)


# ---------- Stage 1-2: cases ----------
def case_drafts(role, variants, offset=0):
    w = MODELS[role]
    def mk(d, v):
        b = orb.body(P.CASE_SYS, P.case_task(v + d["id"]), P.CASE_SCHEMA, w.get("max_tokens", 8000), prefix=sheet(d["id"]))
        if w.get("reasoning_off"):
            b["reasoning"] = {"enabled": False}   # HY4 ignores effort caps; only "off" yields output
        return b
    items = [(f"{d['id']}-{v + offset}", mk(d, v)) for d in DX for v in range(variants)]
    res = run("case" if role == "case" else "case-" + role, role, items)
    cs = {cid: {"dx": int(cid.split("-")[0]), "writer": w["slug"], **c} for cid, c in res.items() if valid_case(c)}
    return cs, grade_cases("case-grade" if role == "case" else "case-grade-" + role, w["slug"], cs)


def cases(variants=3):
    cs, gr = case_drafts("case", variants)
    if MODELS.get("case2"):
        cs2, gr2 = case_drafts("case2", 1, offset=10)   # ids dx-10: never collide with Haiku's dx-0..2
        cs.update(cs2); gr.update(gr2)
    best = {}
    for cid, g in gr.items():
        dx = cs[cid]["dx"]
        sc = g["solve_clue"]
        rank = (TARGET_MIN <= sc <= 6, -abs(sc - 4.5), score(g))   # dsmdle-like difficulty first, then quality
        if passes(g) and (dx not in best or rank > best[dx][1]):
            best[dx] = (cid, rank)
    picked = {str(dx): {**cs[cid], "id": cid, "grade": gr[cid]} for dx, (cid, _) in best.items()}
    save("cases", picked)
    import collections
    print("solve clue of picked cases:", sorted(collections.Counter(c["grade"]["solve_clue"] for c in picked.values()).items()))
    print("picked by writer:", dict(collections.Counter(c["writer"] for c in picked.values())))
    print(f"cases: {len(cs)} generated, {sum(passes(g) for g in gr.values())} passed, {len(picked)}/{len(DX)} diagnoses covered")


# ---------- Stage 3: explanations ----------
def explain():
    cs = load("cases")
    res = run("explain", "explain", [(k, orb.body(P.EXPLAIN_SYS, P.explain_user(sheet(c["dx"]), c["clues"], c.get("ruled_out", "")), P.EXPLAIN_SCHEMA, 5000))
                                     for k, c in cs.items()])
    for k, v in res.items():
        if v and len(v.get("clues", [])) == 6:
            cs[k]["explain"] = v
    save("cases", cs)
    print("explained:", sum("explain" in c for c in cs.values()), "/", len(cs))


# ---------- Stage 4: criterions tiles ----------
def tiles():
    res = run("tiles", "tiles", [(str(d["id"]), orb.body(sheet(d["id"]) + "\n\n" + P.TILES_SYS, "Write the 8 tiles.", P.TILES_SCHEMA, 5000, reasoning="low")) for d in DX])
    g = pick_grader(MODELS["tiles"]["slug"])
    chk = orb.run_batch("tilecheck", g["slug"], [(k, orb.body(P.TILECHECK_SYS, P.tilecheck_user(BYID[int(k)]["name"], NAMES, v["tiles"]), P.TILECHECK_SCHEMA, 5000, reasoning="low"))
                                               for k, v in res.items() if v], provider=g.get("provider"))
    good = {}
    for k, v in chk.items():
        if not v:
            continue
        ok = [t["tile"] for t in v["tiles"] if t["fits"] and not t["giveaway"] and not t["confusable_with"].strip()]
        if len(ok) >= 4:
            good[k] = ok
    # merge with tiles kept from earlier runs (other writer models): more diagnoses can join Groups
    prev = load("tiles_all", {})
    for k, v in good.items():
        prev[k] = list(dict.fromkeys(prev.get(k, []) + v))
    save("tiles_all", prev)
    good = {k: v for k, v in prev.items() if len(v) >= 4}
    save("tiles", good)
    print(f"tiles: {len(good)}/{len(DX)} diagnoses with >=4 usable tiles, {sum(map(len, good.values()))} tiles")


# ---------- Stage 5: duels ----------
def tiles_then_duels():
    """Same model, same leading fact sheet: run tiles first so duels read the sheet prefix from cache."""
    tiles(); duels()


def duels():
    facts_ = load("facts")
    byname = {norm(d["name"]): d["id"] for d in DX}
    pairs = []
    for d in DX:
        for diff in facts_[str(d["id"])]["differentials"]:
            o = byname.get(norm(diff["name"]))
            if o and o != d["id"]:
                pairs.append((d["id"], o))
    res = run("duel", "duel", [(f"{a}-{b}", orb.body(sheet(a) + "\n\n" + P.DUEL_SYS, P.duel_user("", BYID[b]["name"]).strip(), P.DUEL_SCHEMA, 5000, reasoning="low")) for a, b in pairs])
    g = pick_grader(MODELS["duel"]["slug"])
    items = []
    for a, b in pairs:
        v = res.get(f"{a}-{b}")
        if not v:
            continue
        opts = sorted([BYID[a]["name"], BYID[b]["name"]])
        items.append((f"{a}-{b}", orb.body(P.DUELCHECK_SYS, f"Options: {opts[0]} or {opts[1]}\n\nVignette: {v['vignette']}", P.DUELCHECK_SCHEMA, 3000, reasoning="low")))
    chk = orb.run_batch("duelcheck", g["slug"], items, provider=g.get("provider"))
    out = []
    for a, b in pairs:
        k = f"{a}-{b}"
        c = chk.get(k)
        if c and res.get(k) and norm(c["choice"]) == norm(BYID[a]["name"]) and c["clear"]:
            out.append({"answer": a, "other": b, **res[k]})
    save("duels", out)
    print(f"duels: {len(pairs)} pairs, {len(out)} passed")




# ---------- Build: assemble site/content.json ----------
START = "2026-11-01"   # a month of back catalogue on day one
MIN_CASES = 20


def acronym(name):
    words = [w for w in re.split(r"[\s/\-]+", name) if w and w.lower() not in ("and", "of", "due", "to", "the", "or", "other")]
    return "".join(w[0] for w in words if w[0].isalpha()).upper() if len(words) >= 3 else ""


def build():
    rng = random.Random(20261130)
    cs, tl, du = load("cases", {}), load("tiles", {}), load("duels", [])
    case_list = [c for c in cs.values() if "explain" in c and c.get("grade", {}).get("solve_clue", 9) > 1]   # clue-1 solves are giveaways
    if len(case_list) < MIN_CASES:
        print(f"build skipped: {len(case_list)} playable cases, need {MIN_CASES}")
        return
    rng.shuffle(case_list)
    # avoid the same chapter two days running
    for i in range(1, len(case_list)):
        if BYID[case_list[i]["dx"]]["category"] == BYID[case_list[i - 1]["dx"]]["category"]:
            for j in range(i + 1, len(case_list)):
                if BYID[case_list[j]["dx"]]["category"] != BYID[case_list[i - 1]["dx"]]["category"]:
                    case_list[i], case_list[j] = case_list[j], case_list[i]
                    break
    rng.shuffle(du)
    tile_dx = [int(k) for k in tl]
    days = []
    for n, c in enumerate(case_list):
        # groups: 4 diagnoses, at most 2 from one chapter, none the day's case answer
        pool = [d for d in tile_dx if d != c["dx"]]
        rng.shuffle(pool)
        chosen, cats = [], {}
        for d in pool:
            cat = BYID[d]["category"]
            if cats.get(cat, 0) < 2:
                chosen.append(d); cats[cat] = cats.get(cat, 0) + 1
            if len(chosen) == 4:
                break
        groups = [{"dx": d, "tiles": rng.sample(tl[str(d)], 4)} for d in chosen] if len(chosen) == 4 else []
        duel = [du[(n * 5 + i) % len(du)] for i in range(5)] if du else []
        days.append({
            "case": {"id": c["id"], "model": c.get("writer", MODELS["case"]["slug"]), "dx": c["dx"], "clues": c["clues"], "why": c["explain"]["why"], "notes": c["explain"]["clues"], "key": c["explain"]["key"]},
            "groups": groups,
            "duel": [{"id": f"{x['answer']}-{x['other']}", "answer": x["answer"], "other": x["other"], "vignette": x["vignette"], "disc": x["discriminator"]} for x in duel],
        })
    import hashlib, time
    content = {"start": START, "built": time.strftime("%Y-%m-%d %H:%M"),
               "dx": [{"id": d["id"], "name": d["name"], "cat": d["category"], "alt": acronym(d["name"])} for d in DX],
               "days": days}
    content["models"] = {k: v["slug"] for k, v in MODELS.items() if isinstance(v, dict)}
    content["version"] = hashlib.sha1(json.dumps(days).encode()).hexdigest()[:8]
    out = orb.ROOT / "site" / "content.json"
    out.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")))
    print(f"built {len(days)} days -> {out} ({out.stat().st_size // 1024} KB)")


def v0():
    """Playable first version: one Haiku case per diagnosis, GLM grades. Run with INADLE_PROFILE=v0.
    Publishes as soon as cases + explanations exist (>= MIN_CASES), then again when Groups/Duel land."""
    from concurrent.futures import ThreadPoolExecutor
    def case_chain():
        cases(1); explain(); build(); publish("v0: cases")
    with ThreadPoolExecutor(3) as ex:
        fs = [ex.submit(case_chain), ex.submit(tiles), ex.submit(duels)]
        for f in fs:
            try: f.result()
            except Exception as e: print("stage failed:", e, flush=True)
    build(); publish("v0: cases, groups, duel")


def recheck():
    """Re-check fact sheets with GLM, fix flagged ones, then re-audit or rewrite cases whose sheet changed."""
    import shutil
    old = load("facts")
    shutil.copy(D / "facts.json", D / "facts_before_recheck.json")
    facts()
    new = load("facts")
    changed = [k for k in new if new[k] != old.get(k)]
    print("sheets changed:", len(changed), flush=True)
    cs = load("cases")
    hit = {k: c for k, c in cs.items() if k in changed}
    gr = grade_cases("recheck-grade", MODELS["case"]["slug"], {c["id"]: c for c in hit.values()}) if hit else {}
    bad = [k for k, c in hit.items() if c["id"] not in gr or not passes(gr[c["id"]])]
    print(f"cases on changed sheets: {len(hit)}, now failing: {len(bad)}", flush=True)
    if bad:
        # rewrite those diagnoses from the corrected sheet; cases() keeps the best passing draft
        keep = {k: c for k, c in cs.items() if k not in bad}
        global DX
        all_dx = DX
        DX = [d for d in all_dx if str(d["id"]) in bad]
        cases(3)
        fresh = load("cases")
        DX = all_dx
        keep.update(fresh)
        save("cases", keep)
        explain()
    build()
    publish("fact sheets re-checked")


def full():
    """Full run with the bake-off winner. Republishes when done."""
    facts()
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(3) as ex:
        fs = [ex.submit(cases, 3), ex.submit(tiles), ex.submit(duels)]
        for f in fs:
            try: f.result()
            except Exception as e: print("stage failed:", e, flush=True)
    explain()
    build()
    publish("full run")


def publish(msg):
    import subprocess
    root = orb.ROOT
    if not (root / ".git").exists() or not load("cases"):
        return
    subprocess.run(["git", "add", "site/content.json", "data/facts.json", "data/cases.json", "data/tiles.json", "data/duels.json"],
                   cwd=root, capture_output=True)
    r = subprocess.run(["git", "-c", "user.name=Oscar McGuire", "-c", "user.email=OscarMcGuire@users.noreply.github.com",
                        "commit", "-qm", f"content {msg}\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"], cwd=root, capture_output=True, text=True)
    if (root / ".publish").exists():   # created once the GitHub remote exists
        subprocess.run(["sh", "-c", (root / ".publish").read_text()], cwd=root)
    print("published:", msg, r.returncode, flush=True)


if __name__ == "__main__":
    fn = globals()[sys.argv[1]]
    fn(*[int(a) for a in sys.argv[2:]])
