"""E1 static part: run nuScr on each protocol (well-formedness, then projection of every role).

Run from the repository root:  python <this file>
Reads the .scr files in approach/protocols/ and writes runs/nuscr-verdicts.json.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from stjp_core.compiler.nuscr_compiler import NuscrCompiler  # noqa: E402

HERE = Path(__file__).resolve().parent
folder = HERE / "protocols"
compiler = NuscrCompiler()
out = {}
for path in sorted(folder.glob("*.scr")):
    text = path.read_text(encoding="utf-8")
    name = re.search(r"global protocol (\w+)", text).group(1)
    roles = re.findall(r"role (\w+)", text.split("{", 1)[0])
    ok, message = compiler.validate(path)
    row = {"protocol": name, "roles": roles, "well_formed": ok, "check_message": message[:1500], "projection": {}}
    for role in roles:
        try:
            compiler.project_local_type(path, name, role)
            row["projection"][role] = "ok"
        except RuntimeError as error:
            row["projection"][role] = str(error)[-600:]
    row["accepted"] = ok and all(v == "ok" for v in row["projection"].values())
    out[path.name] = row
    failed = [r for r, v in row["projection"].items() if v != "ok"]
    print(f"{path.name:36s} accepted={row['accepted']}  well-formed={ok}  roles that do not project: {failed or 'none'}")
    if not row["accepted"]:
        print("     ", (message or row["projection"][failed[0]]).replace("\n", " | ")[:420])
(HERE.parent / "runs" / "nuscr-verdicts.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
