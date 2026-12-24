"""Execution facts of every trial of the four models (1,440), read from the saved result and provider replies.

Needs no grade. Writes execution.csv and execution_tables.md next to this file. Read-only on the run folders.
"""
import collections, csv, json, pathlib, statistics

R = pathlib.Path(r".\experiments\rebuttal_bench\results\c1v2-20261111")
OUT = pathlib.Path(__file__).resolve().parent
MODELS = {"gpt-5.4": "full-r10-gpt", "gpt-5-mini": "full-r19-mini",
          "DeepSeek-V4-Pro": "full-r10-pro-recovered1", "DeepSeek-V4-Flash": "full-r10-flash-recovered2"}
NAME = {"gpt-5.4": "GPT-5.4", "gpt-5-mini": "GPT-5-mini", "DeepSeek-V4-Pro": "DeepSeek-V4-Pro", "DeepSeek-V4-Flash": "DeepSeek-V4-Flash"}
ARMS = {"maf": "C1-MAF", "langgraph": "C1-LangGraph"}
CASES = {"finance": "Finance", "agenticpay_settlement": "AgenticPay", "react18_migration": "React 18",
         "sdlc_release_gate_concurrent_withhold_v3": "SDLC"}
STOPS = {"manager_finish": "orchestrator chose to finish", "original_case_message_budget_exhausted": "message limit",
         "original_C1_consecutive_wait_budget_exhausted": "waiting limit", "provider_content_filter": "provider content filter",
         "maf_manager_decision_limit_48": "orchestrator-decision limit (48, C1-MAF only)"}


def stop_reason(folder, result):
    if result["outcome"] != "native_returned":
        return result["outcome"]
    text = (folder / "broker-events.jsonl").read_text(encoding="utf-8")
    if result["framework"] == "maf":
        if '"executor_id": "manager_stop"' in text: return "manager_finish"
        if '"executor_id": "limit_stop"' in text: return "maf_manager_decision_limit_48"
        return "maf_returned_unclassified"
    return "manager_finish" if '"status": "finished"' in text else "langgraph_returned_unclassified"


rows = []
for model, archive in MODELS.items():
    for rp in sorted((R / "local" / archive / "runs").glob("*/*/*/*/*/result.json")):
        res = json.loads(rp.read_text(encoding="utf-8"))
        case, arm, mdl, scenario, trial = res["key"].split("/")
        assert mdl == model and arm == res["framework"]
        inp = out = reasoning = cached = n = 0
        for f in (rp.parent / "calls").glob("call-*/response.json"):
            u = json.loads(f.read_text(encoding="utf-8")).get("usage")
            if not u: continue
            inp += u["input_tokens"]; out += u["output_tokens"]; n += 1
            cached += (u.get("input_tokens_details") or {}).get("cached_tokens", 0) or 0
            reasoning += (u.get("output_tokens_details") or {}).get("reasoning_tokens", 0) or 0
        rows.append({"model": model, "arm": arm, "case": case, "scenario": scenario, "trial": int(trial), "key": res["key"],
                     "tokens": res["known_tokens"], "input_tokens": inp, "output_tokens": out, "reasoning_tokens": reasoning,
                     "cached_input_tokens": cached, "replies_with_usage": n, "calls": res["calls"],
                     "messages_delivered": len(res["events"]), "seconds": round(res["seconds"], 1),
                     "outcome": res["outcome"], "stop_reason": stop_reason(rp.parent, res)})
assert len(rows) == 1440 and set(collections.Counter((r["model"], r["arm"], r["case"], r["scenario"]) for r in rows).values()) == {30}
with open(OUT / "execution.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

L = ["# Execution facts per model: C1-MAF and C1-LangGraph", "",
     "All 1,440 trials (four models, 180 trials per model and configuration). No grade is used. "
     f"Tokens are the input plus output tokens of every model call of the trial. "
     f"Trials whose saved replies do not add up to the recorded tokens: {sum(r['input_tokens'] + r['output_tokens'] != r['tokens'] for r in rows)}.", ""]


def table(head, body):
    L.append("| " + " | ".join(head) + " |"); L.append("|" + "|".join(["---"] * 2 + ["---:"] * (len(head) - 2)) + "|")
    L.extend("| " + " | ".join(str(x) for x in b) + " |" for b in body); L.append("")


def facts(g):
    calls = sum(r["calls"] for r in g)
    return [len(g), f"{sum(r['tokens'] for r in g):,}", f"{round(statistics.median(r['tokens'] for r in g)):,}",
            f"{sum(r['calls'] for r in g) / len(g):.1f}", f"{sum(r['messages_delivered'] for r in g) / len(g):.1f}",
            f"{round(sum(r['input_tokens'] for r in g) / calls):,}", f"{round(sum(r['output_tokens'] for r in g) / calls):,}",
            f"{round(sum(r['seconds'] for r in g) / len(g)):,}"]


HEAD = ["Trials", "Runtime tokens", "Median tokens per trial", "Mean model calls per trial", "Mean delivered messages per trial",
        "Mean input tokens per call", "Mean output tokens per call", "Mean seconds per trial"]
L += ["## Size of a trial, per model", ""]
table(["Configuration", "Model"] + HEAD, [[ARMS[a], NAME[m]] + facts([r for r in rows if r["arm"] == a and r["model"] == m]) for a in ARMS for m in MODELS])
L += ["## Size of a trial, per model and use case", ""]
table(["Configuration", "Use case and model"] + HEAD, [[ARMS[a], f"{CASES[c]}, {NAME[m]}"] + facts([r for r in rows if r["arm"] == a and r["model"] == m and r["case"] == c]) for a in ARMS for c in CASES for m in MODELS])
L += ["## How trials ended, per model", "", "Each cell counts trials out of 180.", ""]
reasons = [s for s in list(STOPS) + sorted({r["stop_reason"] for r in rows} - set(STOPS)) if any(r["stop_reason"] == s for r in rows)]
table(["Configuration", "Model"] + [STOPS.get(s, s)[0].upper() + STOPS.get(s, s)[1:] for s in reasons],
      [[ARMS[a], NAME[m]] + [sum(r["stop_reason"] == s for r in rows if r["arm"] == a and r["model"] == m) for s in reasons] for a in ARMS for m in MODELS])
L += ["## How trials ended, per model and use case", "", "Each cell counts trials out of 30, or out of 90 for SDLC.", ""]
table(["Configuration", "Use case and model"] + [STOPS.get(s, s)[0].upper() + STOPS.get(s, s)[1:] for s in reasons],
      [[ARMS[a], f"{CASES[c]}, {NAME[m]}"] + [sum(r["stop_reason"] == s for r in rows if r["arm"] == a and r["model"] == m and r["case"] == c) for s in reasons] for a in ARMS for c in CASES for m in MODELS])
(OUT / "execution_tables.md").write_text("\n".join(L), encoding="utf-8")
print("\n".join(L))
