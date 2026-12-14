import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path


class RealVisitPresentationTests(unittest.TestCase):
    def test_needs_review_species_is_visible_without_being_confirmed(self):
        root = Path(__file__).resolve().parents[2]
        common_dir = Path(subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=root,
            text=True,
        ).strip())
        production_root = common_dir.parent
        executable = root / "macos/Roost/build/Build/Products/Release/Roost.app/Contents/MacOS/Roost"
        with tempfile.TemporaryDirectory(dir=production_root / "data") as temporary:
            snapshot = Path(temporary)
            with sqlite3.connect(production_root / "data/roost.db") as source, sqlite3.connect(snapshot / "roost.db") as destination:
                source.backup(destination)
                destination.execute("DELETE FROM visits WHERE id != ?", ("1cf5d8ac75eb444993e4bb1271af7745",))
                destination.execute("DELETE FROM model_calls WHERE visit_id != ?", ("1cf5d8ac75eb444993e4bb1271af7745",))
                destination.commit()
                destination.execute("PRAGMA journal_mode=DELETE")
            (snapshot / "live").mkdir()
            shutil.copyfile(
                production_root / "data/live/1cf5d8ac75eb444993e4bb1271af7745.mp4",
                snapshot / "live/1cf5d8ac75eb444993e4bb1271af7745.mp4",
            )
            result = subprocess.run(
                [str(executable), "--self-check", str(snapshot)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Roost self-check: 1 recordings, 1 visits,", result.stdout)
        self.assertIn("Review candidates: 待复核·珠颈斑鸠", result.stdout)
        self.assertIn("Confirmed species: \n", result.stdout)


if __name__ == "__main__":
    unittest.main()
