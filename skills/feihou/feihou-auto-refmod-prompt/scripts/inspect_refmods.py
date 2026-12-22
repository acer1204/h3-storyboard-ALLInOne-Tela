#!/usr/bin/env python3
"""Inspect RefMod metadata and tensor shapes without reading tensor payloads."""
import argparse
import json
from pathlib import Path
import struct
import sys

MAX_HEADER_BYTES = 16 * 1024 * 1024
META_KEYS = ("refmod_meta", "audio_refmod_meta")


def inspect_file(filename):
    path = Path(filename).expanduser()
    if path.suffix.lower() != ".safetensors":
        path = Path(str(path) + ".safetensors")
    with path.open("rb") as stream:
        prefix = stream.read(8)
        if len(prefix) != 8:
            raise ValueError("Missing safetensors header length")
        length = struct.unpack("<Q", prefix)[0]
        if not 2 <= length <= MAX_HEADER_BYTES or length > path.stat().st_size - 8:
            raise ValueError("Invalid or oversized safetensors JSON header")
        header = json.loads(stream.read(length))
    if not isinstance(header, dict):
        raise ValueError("Header must be a JSON object")
    embedded = header.get("__metadata__", {})
    if not isinstance(embedded, dict):
        raise ValueError("Invalid safetensors metadata")
    metadata = None
    metadata_source = None
    for key in META_KEYS:
        if key in embedded:
            metadata = json.loads(embedded[key])
            metadata_source = key
            break
    if metadata is None:
        sidecar = path.with_suffix(".json")
        if sidecar.is_file():
            metadata = json.loads(sidecar.read_text(encoding="utf-8-sig"))
            metadata_source = "legacy_sidecar"
    if not isinstance(metadata, dict):
        raise ValueError("No RefMod metadata object; do not infer kind from filename")
    members = metadata.get("members") if metadata.get("kind") == "bundle" else [metadata]
    if not isinstance(members, list) or not members:
        raise ValueError("Missing bundle members")
    summaries = []
    for index, member in enumerate(members):
        if not isinstance(member, dict):
            raise ValueError("Invalid bundle member")
        tags = member.get("tags", [])
        summaries.append({
            "member_index": index,
            "name": member.get("name"),
            "kind": member.get("kind"),
            "concept_type": member.get("concept_type"),
            "mode": member.get("mode"),
            "motion_only_tag_recorded": isinstance(tags, list) and "motion_only" in tags,
        })
    return {
        "path": str(path.resolve()),
        "metadata_source": metadata_source,
        "metadata": metadata,
        "members": summaries,
        "tensor_shapes": {key: value.get("shape") for key, value in header.items()
                          if key != "__metadata__" and isinstance(value, dict)},
        "note": "Header inspection only; runtime ordering, enabled components, copies and motion fidelity are not inferred.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", help="RefMod .safetensors paths (extension optional)")
    args = parser.parse_args()
    results = []
    failed = False
    for filename in args.files:
        try:
            results.append(inspect_file(filename))
        except (OSError, ValueError, TypeError, KeyError) as error:
            failed = True
            results.append({"path": filename, "error": str(error)})
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
