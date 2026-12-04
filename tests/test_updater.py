import concurrent.futures
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "opencode-fork"
CHANNEL = "example-fork"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(path: Path, version: str, arch: str = "arm64", stage_only: bool = False) -> None:
    source = path.with_suffix(".c")
    check = 'if (!strstr(argv[0], "/.fork-update-")) return 7;' if stage_only else ""
    source.write_text(
        '#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n'
        'int main(int argc, char **argv) {\n'
        f'  if (argc == 2 && !strcmp(argv[1], "--version")) {{ {check} puts("{version}"); }}\n'
        '  else if (getenv("OPENCODE_DISABLE_AUTOUPDATE")) puts(getenv("OPENCODE_DISABLE_AUTOUPDATE"));\n'
        '  return 0;\n}\n'
    )
    for command in (
        ["/usr/bin/clang", "-arch", arch, source, "-o", path],
        ["/usr/bin/codesign", "--force", "--sign", "-", path],
    ):
        subprocess.run(command, check=True, capture_output=True, timeout=30)


@unittest.skipUnless(
    platform.system() == "Darwin" and platform.machine() == "arm64",
    "requires Apple Silicon macOS with Xcode Command Line Tools",
)
class UpdaterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixtures = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.fixtures.cleanup)
        root = Path(cls.fixtures.name)
        cls.older = root / "older"
        cls.newer = root / "newer"
        cls.other_channel = root / "other"
        cls.intel = root / "intel"
        cls.failed_readback = root / "failed-readback"
        cls.unsigned = root / "unsigned"

        build(cls.older, f"2.4.2-{CHANNEL}-20261129007")
        build(cls.newer, f"2.4.2-{CHANNEL}-202611291008")
        build(cls.other_channel, "2.4.2-other-fork-20261130001")
        build(cls.intel, f"2.4.3-{CHANNEL}-20261130001", arch="x86_64")
        build(cls.failed_readback, f"2.4.3-{CHANNEL}-20261130001", stage_only=True)
        shutil.copy2(cls.newer, cls.unsigned)
        subprocess.run(
            ["/usr/bin/codesign", "--remove-signature", cls.unsigned],
            check=True, capture_output=True, timeout=15,
        )

    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory(prefix="fork test ")
        self.addCleanup(workspace.cleanup)
        self.binary = Path(workspace.name) / "opencode"
        shutil.copy2(self.older, self.binary)
        self.original = digest(self.binary)

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [CLI, *args],
            env={**os.environ, "OPENCODE_FORK_BINARY": str(self.binary)},
            capture_output=True, text=True, timeout=30,
        )

    def upgrade(self, artifact: Path, *args: str, expected: str = "") -> subprocess.CompletedProcess:
        return self.cli(
            "--print-logs", "--log-level", "INFO", "upgrade", "--channel", CHANNEL,
            "--artifact", str(artifact), "--sha256", expected or digest(artifact), *args,
        )

    def assert_unchanged(self) -> None:
        self.assertEqual(digest(self.binary), self.original)
        self.assertEqual(list(self.binary.parent.glob("opencode.prev-*")), [])

    def test_pass_through_disables_auto_update(self) -> None:
        result = self.cli("run", "example")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "1")

    def test_dry_run_then_upgrade_and_rollback(self) -> None:
        dry_run = self.upgrade(self.newer, "--dry-run")
        self.assertEqual(dry_run.returncode, 0, dry_run.stderr)
        self.assert_unchanged()
        result = self.upgrade(self.newer)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(digest(self.binary), digest(self.newer))
        self.assertIn(self.original, result.stdout)
        result = self.upgrade(self.newer)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already at", result.stdout)
        result = self.cli("rollback", "--channel", CHANNEL, "--sha256", self.original, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(digest(self.binary), digest(self.newer))
        result = self.cli("rollback", "--channel", CHANNEL, "--sha256", self.original)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(digest(self.binary), self.original)
        self.assertEqual(self.cli("--version").stdout.strip(), f"2.4.2-{CHANNEL}-20261129007")

    def test_rejects_invalid_candidates(self) -> None:
        cases = (
            (self.newer, "0" * 64, "does not match"),
            (self.other_channel, "", "did not report"),
            (self.intel, "", "thin arm64"),
            (self.unsigned, "", "codesign"),
        )
        for candidate, expected, error in cases:
            with self.subTest(candidate=candidate.name):
                result = self.upgrade(candidate, expected=expected)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assert_unchanged()

    def test_rejects_downgrade(self) -> None:
        shutil.copy2(self.newer, self.binary)
        result = self.upgrade(self.older)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be newer", result.stderr)
        self.assertEqual(digest(self.binary), digest(self.newer))

    def test_restores_previous_binary_after_failed_readback(self) -> None:
        result = self.upgrade(self.failed_readback)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Restored the previous build", result.stderr)
        self.assertEqual(digest(self.binary), self.original)
        self.assertEqual(self.cli("--version").returncode, 0)

    def test_manual_rollback_recovers_unrunnable_current_build(self) -> None:
        result = self.upgrade(self.newer)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.binary.write_bytes(b"broken binary")
        result = self.cli("rollback", "--channel", CHANNEL, "--sha256", self.original)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(digest(self.binary), self.original)

    def test_concurrent_upgrades_preserve_previous_build(self) -> None:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            installs = [executor.submit(self.upgrade, self.newer) for _ in range(2)]
        for install in installs:
            result = install.result()
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(digest(self.binary), digest(self.newer))
        self.assertEqual(digest(self.binary.with_name("opencode.prev-" + self.original)), self.original)
