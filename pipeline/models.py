"""Which model does which stage. Batch list prices per 1M tokens (in/out), Nov 2026.

Tiering:
- facts (foundation, read by every later stage): strongest batch model on the medical index.
- case (hardest creative task): picked by the bake-off (data/bakeoff.json).
- graders: cheapest model from a DIFFERENT family than the generator.
- explain / tiles / duels: cheap tier once answer and criteria are fixed.
"""

DS41 = {"slug": "deepseek/deepseek-v4.1-flash"}                      # $0.05 / $0.15 batch
DS41_1017 = {"slug": "deepseek/deepseek-v4.1-flash-1017", "provider": ["sail-research"]}           # what ~deepseek/deepseek-flash-latest serves
DS40 = {"slug": "deepseek/deepseek-v4-flash-0731"}                   # $0.048 / $0.144 batch
GLM = {"slug": "z-ai/glm-5.3-flash", "provider": ["deepinfra", "sail-research"]}  # $0.023 / $0.068 batch
HAIKU = {"slug": "anthropic/claude-haiku-5.5"}                       # $0.05 / $0.25 batch
MIMO = {"slug": "xiaomi/mimo-v2.6-flash", "sync": True}              # no batch variant: $0.14 / $0.28
HY4 = {"slug": "tencent/hy4", "sync": True, "reasoning_off": True}                          # no batch variant: $0.417 / $1.25


def family(slug):
    return slug.split("/")[0]


MODELS = {
    "candidates": [DS41, DS40, GLM, HAIKU, MIMO, HY4],
    # round 2 (1 Dec): adds flash-latest; drops HY4 (empty output on 24/24 at full price in round 1)
    "candidates2": [DS41_1017, DS41, DS40, GLM, HAIKU, MIMO],
    "facts": HAIKU,
    "factcheck": GLM,
    "factjudge": DS40,  # third family breaks ties on GLM's flags   # DS4.1 ran out of tokens on 80/134 checks even at low effort
    # cheapest first; pick_grader takes the first one from another family
    "grader_pool": [GLM, DS41, HAIKU],
    "case2": HY4,     # second writer, 1 draft/dx: best measured quality per usable case (bakeoff2)
    "case": HAIKU,    # bake-off winner 30 Nov 2026: fewest too-easy cases, joint-top pass rate (data/bakeoff.json)
    "explain": GLM,
    "tiles": DS41,
    "duel": DS41,
}

# v0 profile: playable quickly, before the bake-off. Haiku writes, GLM grades + explains.
import os
if os.environ.get("INADLE_PROFILE") == "v0":
    MODELS.update({"case2": HY4,     # second writer, 1 draft/dx: best measured quality per usable case (bakeoff2)
    "case": HAIKU, "tiles": HAIKU, "duel": HAIKU, "explain": GLM, "grader_pool": [GLM, DS41]})
