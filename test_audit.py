from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest

import audit


def data_from(output):
    return json.loads(output.split("const DATA=", 1)[1].split(";const $=", 1)[0])


class AuditTest(unittest.TestCase):
    def test_private_report_fields_and_script_delimiter(self):
        report = audit.make_html({
            "repository": "demo",
            "path": r"C:\Users\private\work",
            "remote": "https://name:key@github.com/example/demo",
            "commits": [{
                "author": "private@example.test",
                "email": "another@example.test",
                "subject": r"build C:\Users\private\file </script>",
            }],
        })
        payload = data_from(report)
        for value in ("private@example.test", "another@example.test", "name:key", r"C:\Users"):
            self.assertNotIn(value, report)
        self.assertNotIn("email", payload["commits"][0])
        self.assertIn("<\\/script>", report)
        self.assertEqual(payload["remote"], "[\ube44\uacf5\uac1c]")

    def test_cli_default_counts_files_in_new_subfolder(self):
        script = str(Path(audit.__file__).resolve())
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "fixture"
            repo.mkdir()
            env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

            def git(*args):
                subprocess.run(["git", "-C", str(repo), *args], env=env,
                               capture_output=True, check=True)

            git("init", "--quiet")
            git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                "commit", "--quiet", "--allow-empty", "-m", "Initial")
            git("remote", "add", "origin", "https://github.com/example/demo")
            (repo / "new").mkdir()
            for name in ("a", "b"):
                (repo / "new" / name).write_text(name, encoding="utf8")

            out = root / "report.html"
            subprocess.run([sys.executable, "-B", script, str(repo), "--no-open",
                            "-o", str(out)], env=env, capture_output=True, check=True)
            self.assertNotIn(b"\r\n", out.read_bytes())
            html = out.read_text(encoding="utf8")
            report = data_from(html)
            self.assertEqual(report["dirty_files"], 2)
            self.assertEqual(report["dirty_entries"], 1)
            self.assertEqual(report["total"], 1)
            self.assertEqual(report["remote"], "https://github.com/example/demo")
            self.assertNotIn(str(repo), html)
            self.assertNotIn("test@example.test", html)


if __name__ == "__main__":
    unittest.main()
