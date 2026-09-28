#!/usr/bin/env python3
"""Pack selected CC0 Stylized Nature MegaKit glTFs into self-contained GLBs.

Download the free Standard ZIP from Quaternius, then run:
    python3 tools/import_quaternius_nature.py /path/to/standard.zip
Only the models used by the game are copied. Source textures are resized before
embedding so each instanced species has a small resident texture budget.
"""

import argparse
import hashlib
import io
import json
import struct
import zipfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "https://quaternius.com/packs/stylizednaturemegakit.html"
TREES = [*(f"CommonTree_{i}" for i in range(1, 6)),
         *(f"Pine_{i}" for i in range(1, 5)),
         *(f"TwistedTree_{i}" for i in range(1, 4))]
GROUND = ["Grass_Common_Short", "Grass_Wispy_Tall", "Flower_3_Group",
          "Flower_4_Group", "Fern_1", "Bush_Common_Flowers",
          "Rock_Medium_1", "Rock_Medium_2", "Rock_Medium_3"]


def pad(data, fill):
    return data + fill * (-len(data) % 4)


def convert(archive, name, target):
    prefix = "glTF/"
    gltf = json.loads(archive.read(prefix + name + ".gltf"))
    source_bin = archive.read(prefix + gltf["buffers"][0]["uri"])
    binary = bytearray(pad(source_bin, b"\0"))
    for image in gltf.get("images", []):
        filename = image.pop("uri")
        source = Image.open(io.BytesIO(archive.read(prefix + filename)))
        # The leaf cutout is retained. Filtering high-res bark down to 512 px
        # saves most of the pack size without changing a tree's silhouette.
        limit = 512 if "Leaf" in filename or "Flowers" in filename else 384
        source.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        source.save(buffer, format="PNG", optimize=True)
        data = buffer.getvalue()
        image["bufferView"] = len(gltf["bufferViews"])
        image["mimeType"] = "image/png"
        gltf["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)})
        binary.extend(pad(data, b"\0"))
    gltf["buffers"] = [{"byteLength": len(binary)}]
    document = pad(json.dumps(gltf, separators=(",", ":")).encode(), b" ")
    body = pad(bytes(binary), b"\0")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(document) + 8 + len(body))
                       + struct.pack("<I4s", len(document), b"JSON") + document
                       + struct.pack("<I4s", len(body), b"BIN\0") + body)
    return hashlib.sha256(target.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    source_hash = hashlib.sha256(args.archive.read_bytes()).hexdigest()
    manifest_path = ROOT / "resources/models/manifest.json"
    manifest = json.loads(manifest_path.read_text())
    by_file = {record["file"]: record for record in manifest}
    with zipfile.ZipFile(args.archive) as archive:
        for folder, names in (("trees", TREES), ("vegetation", GROUND)):
            for name in names:
                filename = name.lower() + ".glb"
                relative = f"{folder}/{filename}"
                digest = convert(archive, name, ROOT / "resources/models" / relative)
                by_file[relative] = {"file": relative, "source": SOURCE,
                                     "download": "Stylized Nature MegaKit[Standard].zip",
                                     "source_sha256": source_hash, "author": "Quaternius",
                                     "license": "CC0-1.0", "sha256": digest}
                print(relative)
    manifest_path.write_text(json.dumps(sorted(by_file.values(), key=lambda r: r["file"]), indent=2) + "\n")


if __name__ == "__main__":
    main()
