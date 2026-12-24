"""Per-slot runtime metrics plus cold-path usage for the C1-FSM v2 primary dataset."""
import glob, json, os, re, sys
B = sys.argv[1]
SOURCES = {"finance": "full4", "agenticpay_settlement": "full4", "react18_migration": "full4"}
def sdlc_dir(model): return "full5a" if model == "DeepSeek-V4-Flash" else "full5b"
def usage_of(call_dir):
    p = os.path.join(call_dir, "response.json")
    if not os.path.exists(p): return None
    u = json.load(open(p)).get("usage") or {}
    cached = (u.get("input_tokens_details") or {}).get("cached_tokens")
    return {"input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0), "total": u.get("total_tokens", 0), "cached": cached}
rows, cold = [], []
for model in ("gpt-5.4", "gpt-5-mini", "DeepSeek-V4-Pro", "DeepSeek-V4-Flash"):
    for case in ("finance", "agenticpay_settlement", "react18_migration", "sdlc_release_gate_concurrent_withhold_v3"):
        root = os.path.join(B, SOURCES.get(case) or sdlc_dir(model), model, case)
        for ep in sorted(glob.glob(root + "/episode-*")):
            for stage, pattern in (("authoring", "author-calls/call-*"), ("source_assessment", "source-checklist/calls/call-*")):
                for c in glob.glob(os.path.join(ep, pattern)):
                    u = usage_of(c)
                    if u: cold.append({"model": model, "case": case, "stage": stage, **u})
            for slot in sorted(glob.glob(ep + "/runs/*")):
                r = json.load(open(slot + "/result.json"))
                inp = out = tot = cac = resp = intents = 0; cached_known = True
                for c in glob.glob(slot + "/attempt-*/calls/call-*"):
                    intents += 1
                    u = usage_of(c)
                    if u is None: continue
                    resp += 1; inp += u["input"]; out += u["output"]; tot += u["total"]
                    if u["cached"] is None: cached_known = False
                    else: cac += u["cached"]
                rows.append({"model": model, "case": case, "episode": os.path.basename(ep), "slot": os.path.basename(slot),
                             "scenario": r.get("scenario"), "outcome": r["outcome"], "attempts": r.get("attempts", 0),
                             "infrastructure_retries": r.get("infrastructure_retries", 0), "seconds": r.get("seconds"),
                             "result_tokens": r.get("tokens", 0), "input": inp, "output": out, "total": tot,
                             "cached": cac, "cached_known": cached_known, "responses": resp, "call_intents": intents,
                             "source_tree": SOURCES.get(case) or sdlc_dir(model)})
json.dump({"slots": rows, "cold_path": cold}, open(sys.argv[2], "w"), separators=(",", ":"))
print(len(rows), "slots", len(cold), "cold-path responses")
