"""Read primary Itanium C++ vtable slots from Linux x86 and x64 ELF files."""

from collections import defaultdict
from pathlib import Path
import struct
import subprocess


def _segments(binary: Path):
    listing = subprocess.check_output(["readelf", "-lW", binary], text=True)
    for line in listing.splitlines():
        fields = line.split()
        if fields and fields[0] == "LOAD":
            offset, address, _, size = (int(value, 16) for value in fields[1:5])
            yield address, address + size, offset


def _symbols(binary: Path):
    methods = defaultdict(set)
    tables = {}
    listing = subprocess.check_output(
        ["nm", "-S", "-C", "--defined-only", binary], text=True,
    )
    for line in listing.splitlines():
        fields = line.split(maxsplit=3)
        if len(fields) != 4:
            continue
        address, size = (int(value, 16) for value in fields[:2])
        kind, name = fields[2:]
        if kind.upper() in ("T", "W"):
            methods[address].add(name)
        elif name.startswith("vtable for ") and kind in "rRdDvV":
            tables[name.removeprefix("vtable for ")] = (address, size)
    if not methods or not tables:
        raise ValueError(f"No defined function symbols or vtables in {binary}")
    return methods, tables


def _relative_addends(stream, header, word_size):
    """Return explicit addends for RELA relative relocations."""
    if word_size == 4:
        shoff = struct.unpack_from("<I", header, 32)[0]
        entry_size, count = struct.unpack_from("<HH", header, 46)
        section = struct.Struct("<10I")
        record = struct.Struct("<IIi")
        type_mask = 0xff
    else:
        shoff = struct.unpack_from("<Q", header, 40)[0]
        entry_size, count = struct.unpack_from("<HH", header, 58)
        section = struct.Struct("<II4QII2Q")
        record = struct.Struct("<QQq")
        type_mask = 0xffffffff

    result = {}
    for index in range(count):
        stream.seek(shoff + index * entry_size)
        _, kind, _, _, offset, size, _, _, _, stride = section.unpack(stream.read(section.size))
        if kind != 4:  # SHT_RELA; SHT_REL stores the addend in the slot itself.
            continue
        if stride != record.size or size % stride:
            raise ValueError("Invalid ELF RELA section")
        stream.seek(offset)
        for address, info, addend in record.iter_unpack(stream.read(size)):
            if (info & type_mask) == 8:  # R_X86_64_RELATIVE / R_386_RELATIVE
                result[address] = addend
    return result


def read_primary_vtables(binary: Path, word_size: int):
    """Map each class to a list of slots, keeping exact indices and alias names."""
    methods, tables = _symbols(binary)
    segments = list(_segments(binary))
    word = struct.Struct({4: "<I", 8: "<Q"}[word_size])
    high_bit = 1 << (word_size * 8 - 1)
    classes = {}
    with binary.open("rb") as stream:
        header = stream.read(64)
        elf_class, machine = (1, 3) if word_size == 4 else (2, 62)
        if header[:6] != b"\x7fELF" + bytes((elf_class, 1)) or struct.unpack_from("<H", header, 18)[0] != machine:
            raise ValueError(f"Unexpected ELF architecture in {binary}")
        addends = _relative_addends(stream, header, word_size)
        for class_name, (address, size) in tables.items():
            offset = next((offset + address - begin for begin, end, offset in segments
                           if begin <= address and address + size <= end), None)
            if offset is None or size < 3 * word_size or size % word_size:
                continue
            stream.seek(offset)
            words = [value for (value,) in word.iter_unpack(stream.read(size))]
            if words[0] != 0:
                continue  # Unsupported leading virtual-base offsets.
            slots = []
            for index, raw_word in enumerate(words[2:]):
                if raw_word & high_bit:
                    break  # Start of a secondary vtable (negative offset to top).
                pointer = addends.get(address + (index + 2) * word_size, raw_word)
                slots.append(tuple(sorted(methods.get(pointer, ()))))
            if any(slots):
                classes[class_name] = slots
    if not classes:
        raise ValueError(f"No primary vtables resolved in {binary}")
    return classes


def qualified_method_slots(classes):
    """Return only methods declared in the named class and retain ambiguity."""
    result = defaultdict(set)
    for class_name, slots in classes.items():
        for index, names in enumerate(slots):
            for name in names:
                if not name.startswith(class_name + "::"):
                    continue
                result[name].add(index)
                result[name.rsplit("(", 1)[0].strip()].add(index)
    return result
