#!/usr/bin/env python3
"""Dump primary TF2 Linux x86 VTables using the ELF load segment mapping."""

import argparse
import json
from pathlib import Path
import time

from elf_vtables import read_primary_vtables


UNRESOLVED = "(unresolved virtual slot)"


def dump_library_vtables(binary_path: Path, lib_name: str) -> dict[str, dict]:
    classes = read_primary_vtables(binary_path, 4)
    result = {}
    for class_name, slots in classes.items():
        rows = []
        for aliases in slots:
            declared = [name for name in aliases if name.startswith(class_name + "::")]
            name = (declared or aliases or (UNRESOLVED,))[0]
            rows.append([None, name])
        result[class_name] = {"library": lib_name, "methods": rows}
    return result


def _method_slots(payload):
    index = {}
    for cls, data in payload.get("classes", {}).items():
        for slot, (_, method) in enumerate(data["methods"]):
            if method.startswith(cls + "::"):
                index.setdefault((data["library"], method), set()).add(slot)
    return index


def vtable_changes(previous, current):
    before = _method_slots(previous)
    after = _method_slots(current)
    changes = []
    for library, method in sorted(before.keys() & after.keys()):
        old, new = before[library, method], after[library, method]
        if len(old) != 1 or len(new) != 1 or old == new:
            continue
        changes.append({
            "type": "vtable",
            "name": method,
            "library": library,
            "platform": "linux",
            "oldValue": str(next(iter(old))),
            "newValue": str(next(iter(new))),
        })
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path)
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--out", type=Path,
                        default=Path(__file__).resolve().parents[1] / "artifacts" / "tf2-vtables.json")
    args = parser.parse_args()
    if not args.server and not args.engine:
        parser.error("provide --server or --engine")

    classes = {}
    # Keep the server class on duplicate names, as the catalog has always done.
    if args.engine:
        classes.update(dump_library_vtables(args.engine, "engine"))
    if args.server:
        classes.update(dump_library_vtables(args.server, "server"))
    payload = {
        "schemaVersion": 2,
        "platform": "linux",
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "totalClasses": len(classes),
        "classes": classes,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, separators=(",", ":"))
        stream.write("\n")
    print(f"Dumped {len(classes)} primary Linux x86 vtables to {args.out}")


if __name__ == "__main__":
    main()
