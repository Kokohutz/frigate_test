import os
import tempfile
import unittest
from unittest.mock import patch

from frigate.util import processor
from frigate.util.processor import missing_instructions


class TestMissingInstructions(unittest.TestCase):
    def missing(self, cpuinfo: str, machine: str = "x86_64") -> list[str]:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "cpuinfo")
            with open(path, "w") as f:
                f.write(cpuinfo)
            with patch.object(processor, "CPUINFO", path):
                return missing_instructions(machine)

    def test_modern_processor_lacks_nothing(self):
        self.assertEqual(self.missing("flags\t\t: fpu sse4_2 avx avx2\n"), [])

    def test_small_nas_lacks_both(self):
        self.assertEqual(
            self.missing("model name\t: J3455\nflags\t\t: fpu sse4_2\n"),
            ["avx", "avx2"],
        )

    def test_older_processor_lacks_the_second(self):
        self.assertEqual(self.missing("flags\t\t: fpu avx\n"), ["avx2"])

    def test_arm_needs_none_of_them(self):
        self.assertEqual(self.missing("Features\t: fp asimd\n", "aarch64"), [])

    def test_unknown_rules_nothing_out(self):
        self.assertEqual(self.missing("model name\t: ?\n"), [])
        with patch.object(processor, "CPUINFO", "/does/not/exist"):
            self.assertEqual(missing_instructions("x86_64"), [])
