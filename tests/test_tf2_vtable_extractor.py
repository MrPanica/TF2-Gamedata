"""Regression coverage for Linux VTables in load segments with a file bias."""

import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
from elf_vtables import qualified_method_slots, read_primary_vtables

spec = importlib.util.spec_from_file_location("dump_vtables", TOOLS / "dump-tf2-vtables.py")
dump = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dump)


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("g++"), "requires Linux g++")
class TestVtables(unittest.TestCase):
    def test_rel_and_rela_vtables_keep_exact_indices(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "test.cpp"
            source.write_text("""
                class Fixture {
                public:
                  virtual int first();
                  virtual int second();
                };
                int Fixture::first() { return 1; }
                int Fixture::second() { return 2; }
                extern "C" Fixture *create() {
                  static Fixture fixture;
                  return &fixture;
                }
            """, encoding="utf-8")
            for width in (32, 64):
                with self.subTest(width=width):
                    binary = directory / f"test{width}.so"
                    subprocess.run([
                        "g++", f"-m{width}", "-shared", "-fPIC", "-fno-rtti",
                        "-fno-exceptions", "-fvisibility=hidden", "-nostdlib",
                        "-Wl,-z,separate-code", "-o", binary, source,
                    ], check=True)
                    symbol = next(line for line in subprocess.check_output(
                        ["nm", "-S", "-C", binary], text=True,
                    ).splitlines() if line.endswith("vtable for Fixture"))
                    address = int(symbol.split()[0], 16)
                    loads = [line.split() for line in subprocess.check_output(
                        ["readelf", "-lW", binary], text=True,
                    ).splitlines() if line.lstrip().startswith("LOAD ")]
                    offset, vaddr, _, size = next(
                        numbers for fields in loads
                        if (numbers := tuple(int(field, 16) for field in fields[1:5]))
                        and numbers[1] <= address < numbers[1] + numbers[3]
                    )
                    self.assertNotEqual(offset, vaddr)
                    methods = qualified_method_slots(read_primary_vtables(binary, width // 8))
                    self.assertEqual(methods["Fixture::first()"], {0})
                    self.assertEqual(methods["Fixture::second()"], {1})
                    if width == 32:
                        self.assertEqual(
                            dump.dump_library_vtables(binary, "server")["Fixture"]["methods"],
                            [[None, "Fixture::first()"], [None, "Fixture::second()"]],
                        )

    def test_changelog_uses_same_class_and_signature(self):
        old = {"classes": {"A": {"library": "server", "methods": [
            [None, "A::unchanged()"], [None, "A::changed()"],
        ]}}}
        new = {"classes": {"A": {"library": "server", "methods": [
            [None, "A::unchanged()"], [None, "B::unrelated()"], [None, "A::changed()"],
        ]}}}
        self.assertEqual(dump.vtable_changes(old, new), [{
            "type": "vtable", "name": "A::changed()", "library": "server",
            "platform": "linux", "oldValue": "1", "newValue": "2",
        }])
