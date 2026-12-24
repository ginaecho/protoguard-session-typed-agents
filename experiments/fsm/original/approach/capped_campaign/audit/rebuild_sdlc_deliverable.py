"""Replace SDLC trial records in the curated C1-FSM v2 folder and runs.zip with the corrected rerun (full5a/full5b).

runs.zip is rewritten in place (the C: drive has too little free space for a second copy):
kept members are moved down over the superseded SDLC trial entries, the rerun records are
appended, and a new central directory is written. If interrupted, rebuild runs.zip from the
.tar.xz archives. Episode-level authoring files are verified byte-identical between full4 and full5.
The caller sends superseded curated SDLC trial folders to the Recycle Bin before running this.
"""
import hashlib, json, re, tarfile, zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEST = REPO / "docs" / "benchmark" / "analysis" / "experiment" / "fsm"
ARCH = REPO / "runs" / "20261109_2010_fsm_v2"
CASE = "sdlc_release_gate_concurrent_withhold_v3"
TRIAL = re.compile(rf"(full5[ab])/([^/]+)/{CASE}/episode-(\d+)/runs/([^/]+)/(.+)")
EPISODE = re.compile(rf"(full5[ab])/([^/]+)/{CASE}/episode-(\d+)/(author-result\.json|input-bindings\.json|author-input\.json)$")
CURATED = re.compile(r"(binding\.json|result\.json|attempt-\d+/(events\.jsonl|result\.json))$")
SUPERSEDED = re.compile(r"runs/[^/]+/sdlc/ep\d+/trials/")
CHUNK = 1 << 20


def members():
    for name in ("full5b.tar.xz", "full5a.tar.xz"):
        with tarfile.open(ARCH / name) as tar:
            for m in tar:
                if m.isfile():
                    yield m.name, tar.extractfile(m).read()


def frozen_episode_files(zf):
    return {i.filename: zf.read(i) for i in zf.infolist()
            if re.fullmatch(r"runs/[^/]+/sdlc/ep\d+/(author-result|input-bindings|author-input)\.json", i.filename)}


def compact(zf):
    """Drop superseded members by moving every kept member's local record down; returns the new end."""
    infos = sorted(zf.infolist(), key=lambda i: i.header_offset)
    ends = [i.header_offset for i in infos[1:]] + [zf.start_dir]
    write, kept = 0, []
    for info, end in zip(infos, ends):
        if SUPERSEDED.match(info.filename):
            continue
        read, size = info.header_offset, end - info.header_offset
        info.header_offset = write
        while size:
            n = min(CHUNK, size)
            zf.fp.seek(read); block = zf.fp.read(n)
            zf.fp.seek(write); zf.fp.write(block)
            read += n; write += n; size -= n
        kept.append(info)
    zf.filelist = kept
    zf.NameToInfo = {i.filename: i for i in kept}
    zf.start_dir = write
    zf.fp.seek(write)
    zf._didModify = True
    return len(infos) - len(kept)


def main():
    path = DEST / "runs.zip"
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        frozen = frozen_episode_files(zf)
        removed = compact(zf)
        checked, slots, added = 0, set(), 0
        for name, data in members():
            if (e := EPISODE.match(name)):
                if frozen[f"runs/{e[2]}/sdlc/ep{e[3]}/{e[4]}"] != data:
                    raise ValueError(f"frozen episode file differs: {name}")
                checked += 1
            elif (t := TRIAL.match(name)):
                if "/http-" in t[5]:
                    continue  # same exclusion as the full4 zip
                rel = f"{t[2]}/sdlc/ep{t[3]}/trials/{t[4]}/{t[5]}"
                if "runs/" + rel in zf.NameToInfo:
                    raise ValueError(f"duplicate member: {rel}")
                zf.writestr("runs/" + rel, data); added += 1
                if t[5] == "binding.json":
                    slots.add(rel)
                if CURATED.fullmatch(t[5]):
                    target = DEST / "runs" / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
            elif re.fullmatch(r"full5[ab]/(manifest|completed-\d+)\.json", name):
                target = f"runs/campaign/{name.replace('/', '-')}"
                zf.writestr(target, data); (DEST / target).write_bytes(data); added += 1
        if checked != 60 or len(slots) != 360:
            raise ValueError(f"expected 60 frozen episode files and 360 SDLC slots, got {checked} and {len(slots)}")
    with zipfile.ZipFile(path) as zf:
        if zf.testzip() is not None:
            raise ValueError("zip CRC check failed")
        digests = {i.filename: hashlib.sha256(zf.read(i)).hexdigest() for i in zf.infolist()}
    (DEST / "runs" / "zip-member-sha256.json").write_text(json.dumps(digests, indent=0, sort_keys=True), encoding="utf-8")
    print(json.dumps({"removed_superseded": removed, "added": added, "frozen_episode_files_verified": checked,
                      "sdlc_slots": len(slots), "zip_members": len(digests), "zip_bytes": path.stat().st_size}))


if __name__ == "__main__":
    main()
