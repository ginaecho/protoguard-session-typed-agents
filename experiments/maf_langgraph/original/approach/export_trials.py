"""Write a compact, readable record of every C1-MAF and C1-LangGraph trial (1,440) into runs/trials/.

usage: python export_trials.py <output folder>      (the runs/trials folder of this experiment)

Per trial, in <case>/<framework>/<model>/<scenario>/<trial>/ :
  result.json   the trial's own result file, unchanged: outcome, tokens, calls, seconds and every delivered message
  turns.jsonl   one line per model call, in order: who was called, the reply text and the token usage
  grade.json    the judge's verdict and its three opinions (only for trials that are graded)
Short folder names keep every path well under the Windows limit of 260 characters.
The prompts, the HTTP records and the framework's internal events are not copied; they stay in the archives
named in runs/trials/README.md. Read-only on the run folders.
"""
import hashlib, json, pathlib, shutil, sys

R = pathlib.Path(r".\experiments\rebuttal_bench\results\c1v2-20261111")
OUT = pathlib.Path(sys.argv[1])
MODELS = {"gpt-5.4": ("full-r10-gpt", "judge-copilot-full-gpt-r2"),
          "gpt-5-mini": ("full-r19-mini", "judge-copilot-full-mini-r2"),
          "DeepSeek-V4-Pro": ("full-r10-pro-recovered1", "judge-copilot-full-pro-r2"),
          "DeepSeek-V4-Flash": ("full-r10-flash-recovered2", "judge-copilot-full-flash-r2")}
CASE = {"finance": "finance", "agenticpay_settlement": "agenticpay", "react18_migration": "react18",
        "sdlc_release_gate_concurrent_withhold_v3": "sdlc"}
index = []
for model, (archive, judge) in MODELS.items():
    graded = 0
    for rp in sorted((R / "local" / archive / "runs").glob("*/*/*/*/*/result.json")):
        raw = rp.read_bytes()
        res = json.loads(raw)
        case, arm, mdl, scenario, trial = res["key"].split("/")
        assert mdl == model
        dst = OUT / CASE[case] / arm / model / scenario / trial
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "result.json").write_bytes(raw)
        lines = []
        for call in sorted((rp.parent / "calls").glob("call-*")):
            intent = json.loads((call / "intent.json").read_text(encoding="utf-8"))
            line = {"call": int(call.name.split("-")[1]), "role": intent["role"], "model": intent["model"],
                    "prompt_sha256": hashlib.sha256((intent["system"] + "\n" + intent["prompt"]).encode("utf-8")).hexdigest()}
            reply = call / "response.json"
            if reply.is_file():
                r = json.loads(reply.read_text(encoding="utf-8"))
                line.update({"reply": r.get("text"), "usage": r.get("usage"), "response_id": r.get("response_id")})
            else:
                line["reply"] = None
            lines.append(json.dumps(line, ensure_ascii=False))
        (dst / "turns.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        item = R / judge / "items" / res["key"]
        has_grade = (item / "grading-result.json").is_file() and all((item / f"opinion-{i}.json").is_file() for i in (1, 2, 3))
        if has_grade:
            g = json.loads((item / "grading-result.json").read_text(encoding="utf-8"))
            g["opinions"] = [json.loads((item / f"opinion-{i}.json").read_text(encoding="utf-8")) for i in (1, 2, 3)]
            (dst / "grade.json").write_text(json.dumps(g, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
            graded += 1
        elif (dst / "grade.json").exists():
            (dst / "grade.json").unlink()
        index.append({"key": res["key"], "folder": "/".join(dst.relative_to(OUT).parts), "calls": len(lines),
                      "result_sha256": hashlib.sha256(raw).hexdigest(), "graded": has_grade})
    print(model, sum(x["key"].split("/")[2] == model for x in index), "trials,", graded, "with a grade", flush=True)
assert len(index) == 1440
(OUT / "index.json").write_text(json.dumps(index, indent=0), encoding="utf-8", newline="\n")
print("longest path inside the output folder:", max(len(str(p.relative_to(OUT))) for p in OUT.rglob("*") if p.is_file()))
