"""Exercise the bounded delay bin function stored in the OAI patch."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class NativeTelemetryTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler unavailable")
    def test_delay_bin_boundaries(self):
        patch = (Path(__file__).resolve().parents[1] / "vendor/e2/oai-m1-rlc-timing.patch").read_text()
        added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        start = added.index("static inline unsigned ranlab_delay_bin(")
        end = added.index("\n}", start) + 2
        function = added[start:end]
        source = """#include <stdint.h>
#include <assert.h>
""" + function + """
int main(void) {
  const uint64_t upper[] = {1000,2000,5000,10000,20000,50000,100000,200000,500000,1000000,5000000};
  assert(ranlab_delay_bin(0) == 0);
  for (unsigned i = 0; i < 11; ++i) {
    assert(ranlab_delay_bin(upper[i]) == i);
    assert(ranlab_delay_bin(upper[i] + 1) == i + 1);
  }
  assert(ranlab_delay_bin(UINT64_MAX) == 11);
  return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            source_path = Path(directory) / "test.c"
            executable = Path(directory) / "test"
            source_path.write_text(source)
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(source_path), "-o", str(executable)], check=True)
            subprocess.run([str(executable)], check=True)
