"""Every workflow says what it costs and what it needs first, in docs/costs.md."""
import pathlib
import re
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent


class Costs(unittest.TestCase):
    def test_every_reusable_workflow_has_a_row(self):
        text = (ROOT / "docs/costs.md").read_text()
        rows = dict(re.findall(r"^\| \[`([a-z-]+)`\]\(\S+\) \| (.+) \|$", text, re.M))
        reusable = {
            p.stem for p in (ROOT / ".github/workflows").glob("*.yml")
            # YAML reads the key `on` as true.
            if "workflow_call" in (yaml.safe_load(p.read_text()).get(True) or {})
        }
        self.assertEqual(reusable, set(rows))
        for name, cells in rows.items():
            minutes, needs = cells.split(" | ")
            self.assertRegex(minutes, r"\d", name)
            self.assertTrue(needs.strip(), name)


if __name__ == "__main__":
    unittest.main()
