"""Check the small protocols behind Figure 1 of the paper (Appendix C). No model is called; needs nuScr.

    python experiments/figure_protocols/check.py

a_bad, a_good       a choice followed by a wait for both replies (React 18, panel b of the figure)
a_good_directed     a_good in the form that the official nuScr build reads (see below)
b_bad, b_good       a role that is not told which branch was chosen (the SDLC release decision)
c_good, c_reordered approval before the final analysis, and the same messages in the wrong order (Finance, panel c)
d_check.py          four local rules that wait for each other in a circle (AgenticPay, panel d)
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from protoguard import compiler  # noqa: E402
from protoguard.normalize import normalize  # noqa: E402

# What the official nuScr build answers. The paper used a research version of nuScr with a more general
# projection, which also accepts a_good.scr. The official build wants every branch of a choice to start
# with a message to the same role, so it accepts the same repair only as a_good_directed.scr.
EXPECTED = {"a_bad": False, "a_good": False, "a_good_directed": True, "b_bad": False, "b_good": True,
            "c_good": True, "c_reordered": True}


def main() -> int:
    wrong = 0
    for name, accepted in EXPECTED.items():
        try:
            moved = HERE / f".{name}.scr"       # messages written after a choice are first moved into its branches
            moved.write_text(normalize((HERE / f"{name}.scr").read_text(encoding="utf-8"))[0], encoding="utf-8")
            compiler.project(moved)
            verdict, detail = True, ""
        except compiler.InvalidProtocol as error:
            verdict, detail = False, " ".join(str(error).split())[:110]
        finally:
            moved.unlink(missing_ok=True)
        wrong += verdict != accepted
        print(f"{name + '.scr':<22}{'accepted' if verdict else 'rejected':<10}{detail}")
    print("\nThe official nuScr build wants every branch of a choice to start with a message to the same role, so it\n"
          "rejects a_bad.scr and a_good.scr for that form. The nuScr version of the paper accepts the repair\n"
          "a_good.scr; the official build accepts the same repair written as a_good_directed.scr.\n"
          "c_reordered.scr is accepted: nuScr checks the structure of a protocol, not the business rule that\n"
          "approval comes first. That rule holds because the protocol in use states it (c_good.scr).\n")
    wrong += subprocess.run([sys.executable, str(HERE / "d_check.py")]).returncode
    return int(bool(wrong))


if __name__ == "__main__":
    raise SystemExit(main())
