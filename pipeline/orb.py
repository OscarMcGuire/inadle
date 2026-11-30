"""Tiny OpenRouter client: batch API (default) plus sync for models with no batch variant.

Every stage goes through run_batch(). Results are cached on disk by a hash of
(model, request body), so re-running a stage never pays twice.
"""
import hashlib, json, os, pathlib, ssl, sys, time, urllib.request, urllib.error

_CTX = ssl.create_default_context(cafile='/etc/ssl/cert.pem')

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
LEDGER = ROOT / "data" / "ledger.jsonl"


def _key():
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("OPENROUTER_API_KEY="):
            return line.split("=", 1)[1].strip()
    return os.environ["OPENROUTER_API_KEY"]


def _req(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        "https://openrouter.ai/api/v1" + path, data=data, method=method,
        headers={"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"})
    for attempt in range(12):   # ride out network blips / sleep (about 20 min total)
        try:
            with urllib.request.urlopen(r, timeout=120, context=_CTX) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path} -> {e.code}: {e.read()[:800]!r}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            dns = "nodename nor servname" in str(e) or "Name or service not known" in str(e)
            if method == "POST" and path == "/batches" and not dns:
                raise   # may have reached the server: never risk submitting the same batch twice
            print(f"  network error ({e}); retry {attempt + 1}", file=sys.stderr, flush=True)
            time.sleep(min(10 * 2 ** attempt, 180))
    raise RuntimeError(f"{method} {path}: network unavailable")


def _h(model, body):
    return hashlib.sha256(json.dumps([model, body], sort_keys=True).encode()).hexdigest()[:24]


def _log(stage, model, mode, usage):
    with LEDGER.open("a") as f:
        f.write(json.dumps({"t": time.time(), "stage": stage, "model": model, "mode": mode, **usage}) + "\n")


def _parse(content):
    content = content.strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        return json.loads(content)
    except Exception:
        s, e = content.find("{"), content.rfind("}")
        return json.loads(content[s:e + 1])


def body(system, user, schema=None, max_tokens=2000, reasoning=None, temperature=None, prefix=None):
    """prefix: the fixed start of the user message (e.g. a diagnosis fact sheet). When given, the system
    prompt and the prefix carry cache_control breakpoints so Anthropic caches them; DeepSeek/GLM cache
    shared prefixes automatically, and the same layout serves both."""
    if prefix is None:
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    else:
        cc = {"type": "ephemeral"}
        msgs = [{"role": "system", "content": [{"type": "text", "text": system, "cache_control": cc}]},
                {"role": "user", "content": [{"type": "text", "text": prefix, "cache_control": cc},
                                             {"type": "text", "text": user}]}]
    b = {"messages": msgs, "max_tokens": max_tokens}
    if schema:
        b["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "strict": True, "schema": schema}}
    if reasoning:
        b["reasoning"] = {"effort": reasoning}
    if temperature is not None:
        b["temperature"] = temperature
    return b


def run_batch(stage, model, items, sync=False, poll=20, provider=None):
    """items: list of (custom_id, body). Returns {custom_id: parsed_json_or_None}."""
    out, todo = {}, []
    for cid, b in items:
        p = CACHE / f"{_h(model, b)}.json"
        try:
            out[cid] = json.loads(p.read_text())["parsed"]
        except (FileNotFoundError, json.JSONDecodeError):   # missing, or half-written by a killed run
            todo.append((cid, b, p))
    if not todo:
        return out
    print(f"[{stage}] {model}: {len(todo)} new requests ({len(out)} cached), {'sync' if sync else 'batch'}", flush=True)

    def store(cid, p, content, usage):
        try:
            parsed = _parse(content)
        except Exception:
            parsed = None
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"parsed": parsed, "raw": content, "usage": usage}))
        tmp.replace(p)   # atomic: a killed run never leaves a half-written cache file
        out[cid] = parsed

    if sync:
        from concurrent.futures import ThreadPoolExecutor
        def one(t):
            cid, b, p = t
            for attempt in range(3):
                try:
                    r = _req("POST", "/chat/completions", {"model": model, **b, **({"provider": {"only": provider}} if provider else {}), "usage": {"include": True}})
                    u = r.get("usage", {})
                    _log(stage, model, "sync", {k: u.get(k) for k in ("prompt_tokens", "completion_tokens", "cost")})
                    store(cid, p, r["choices"][0]["message"]["content"] or "", u)
                    return
                except Exception as e:
                    print("  retry", cid, e, file=sys.stderr)
                    time.sleep(3)
        if todo:
            one(todo[0])   # warm the provider's prefix cache before fanning out
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(one, todo[1:]))
        return out

    # Resume a batch already submitted for exactly this set of requests.
    sig = hashlib.sha256("|".join(sorted(p.name for _, _, p in todo)).encode()).hexdigest()[:16]
    pend = CACHE.parent / "pending" / f"{stage}-{model.replace('/', '_')}-{sig}.txt"
    pend.parent.mkdir(exist_ok=True)
    if pend.exists():
        bid = pend.read_text().strip()
        print(f"  resuming batch {bid}", flush=True)
    else:
        head = {"endpoint": "/v1/chat/completions", "model": model}
        if provider:
            head["provider"] = {"only": provider}
        batch = _req("POST", "/batches", {**head,
                                         "requests": [{"custom_id": cid, "body": b} for cid, b, _ in todo]})
        bid = batch["id"]
        pend.write_text(bid)
        print(f"  batch {bid} submitted", flush=True)
        time.sleep(10)
    misses = 0
    while True:
        try:
            st = _req("GET", f"/batches/{bid}")
        except RuntimeError as e:
            if "404" in str(e) and misses < 20:
                misses += 1
                time.sleep(poll)
                continue
            raise
        if st["status"] in ("completed", "failed", "expired", "cancelled"):
            break
        rc = st.get("request_counts") or {}
        print(f"  {st['status']} {rc.get('completed', 0)}/{rc.get('total', '?')}", flush=True)
        time.sleep(poll)
    if st["status"] != "completed":
        pend.unlink(missing_ok=True)   # so a re-run submits afresh instead of resuming a dead batch
        raise RuntimeError(f"batch {bid} {st['status']}: {st.get('error')}")
    results = st.get("results")
    if results is None:
        results = _req("GET", f"/batches/{bid}/results").get("data", [])
    by = {cid: p for cid, _, p in todo}
    cost = 0.0
    for r in results:
        cid = r["custom_id"]
        resp = r.get("response")
        if not resp:
            print("  error", cid, r.get("error"), file=sys.stderr)
            continue
        bodyr = resp.get("body", resp)
        u = bodyr.get("usage", {})
        cost += u.get("cost") or 0
        store(cid, by[cid], bodyr["choices"][0]["message"]["content"] or "", u)
    cost = cost or (st.get("usage") or {}).get("cost")
    _log(stage, model, "batch", {"batch": bid, "n": len(results), "cost": cost, **{k: (st.get("usage") or {}).get(k) for k in ("prompt_tokens", "completion_tokens")}})
    print(f"  done: {len(results)} results, cost ${cost}", flush=True)
    pend.unlink(missing_ok=True)
    return out
