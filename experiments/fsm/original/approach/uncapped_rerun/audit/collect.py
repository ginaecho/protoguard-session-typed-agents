"""Download the completed VM export and verify every transfer chunk before extraction."""
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parent
BASE = ("https://management.azure.com/subscriptions/<subscription-id>/"
        "resourceGroups/<resource-group>/providers/Microsoft.Resources/"
        "templateSpecs/fsmuncapped20261110")


def get(url):
    result = subprocess.run(["az.cmd", "rest", "--method", "get", "--url",
                             url + "?api-version=2022-02-01", "--output", "json"],
                            capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def main():
    spec = get(BASE)
    description = spec["properties"]["description"]
    match = re.fullmatch(r"fsm-v2 transfer sha256=([a-f0-9]{64}) bytes=(\d+) chunks=(\d+)", description)
    if not match:
        raise ValueError("Unexpected export manifest")
    expected, size, chunks = match.groups()
    partial = ROOT / "evidence.tar.xz.partial"
    with partial.open("xb") as stream:
        for number in range(int(chunks)):
            version = get(BASE + f"/versions/c{number:04d}")
            metadata = version["properties"]["mainTemplate"]["metadata"]
            data = base64.b64decode(metadata["d"], validate=True)
            if hashlib.sha256(data).hexdigest() != metadata["sha"]:
                raise ValueError(f"Transfer chunk {number} hash mismatch")
            stream.write(data)
            print("verified chunk", number + 1, "/", chunks, flush=True)
    data = partial.read_bytes()
    if len(data) != int(size) or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Complete export hash or size mismatch")
    final = ROOT / "evidence.tar.xz"
    if final.exists():
        raise ValueError("Refuse to replace an existing verified export")
    partial.rename(final)
    destination = ROOT / "vm-export"
    if destination.exists():
        raise ValueError("Refuse to overwrite extracted evidence")
    with tarfile.open(final) as archive:
        archive.extractall(destination, filter="data")
    (ROOT / "transfer-verification.json").write_text(
        json.dumps({"sha256": expected, "bytes": int(size), "chunks": int(chunks),
                    "archive": final.name, "extracted": destination.name}, indent=2))
    print("verified export", expected, "bytes", size)


if __name__ == "__main__":
    main()
