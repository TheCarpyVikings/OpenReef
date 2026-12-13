"""The build planner's catalogue must hang together: every reference resolves, every
part is priced or marked to price, and nothing private gets into the public repo."""

import json
import re
import unittest
from datetime import date
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parent.parent / "catalogue" / "catalogue.json"
ROLES = {"pick", "pulled-in", "always"}
KIT = {"included", "never"}
PRINT_STATUS = {"tested", "printed", "in-test", "not-designed"}


def load():
    return json.loads(CATALOGUE.read_text(encoding="utf-8"))


def is_date(value):
    try:
        date.fromisoformat(value)
        return True
    except (TypeError, ValueError):
        return False


class CatalogueShape(unittest.TestCase):
    def setUp(self):
        self.cat = load()

    def test_top_level(self):
        for key in ("version", "updated", "region", "currency", "parts", "materials", "prints", "modules", "rules"):
            self.assertIn(key, self.cat)
        self.assertTrue(is_date(self.cat["updated"]))

    def check_buy(self, where, entries):
        for entry in entries:
            with self.subTest(where=where, url=entry.get("url")):
                for key in ("shop", "url", "price", "pack", "checked"):
                    self.assertIn(key, entry)
                self.assertTrue(entry["url"].startswith("https://"))
                self.assertGreater(entry["price"], 0)
                self.assertIsInstance(entry["pack"], int)
                self.assertGreaterEqual(entry["pack"], 1)
                self.assertTrue(is_date(entry["checked"]))
                if "currency" in entry:
                    self.assertRegex(entry["currency"], r"^[A-Z]{3}$")
                    self.assertNotEqual(entry["currency"], self.cat["currency"], "leave out the default currency")

    def test_parts_are_priced_or_marked_to_price(self):
        for pid, part in self.cat["parts"].items():
            with self.subTest(part=pid):
                self.assertTrue(part.get("name"))
                self.assertTrue(part.get("spec"))
                self.assertIn(part.get("kit"), KIT)
                buy = part.get("buy", [])
                self.assertTrue(buy or part.get("to_price") is True,
                                "a part needs a dated price or to_price: true")
                self.check_buy(pid, buy)

    def test_materials(self):
        for mid, material in self.cat["materials"].items():
            self.assertGreater(material.get("grams_per_pack", 0), 0, mid)
            self.check_buy(mid, material["buy"])

    def test_prints(self):
        for pid, item in self.cat["prints"].items():
            with self.subTest(print=pid):
                self.assertTrue(item.get("name"))
                self.assertIn(item.get("material"), self.cat["materials"])
                self.assertIn(item.get("status"), PRINT_STATUS)
                grams = item.get("grams_estimate")
                self.assertTrue(grams is None or grams >= 0)


class CatalogueReferences(unittest.TestCase):
    def setUp(self):
        self.cat = load()
        self.modules = self.cat["modules"]

    def test_module_references_resolve(self):
        for mid, module in self.modules.items():
            with self.subTest(module=mid):
                self.assertTrue(module.get("name"))
                self.assertIn(module.get("role"), ROLES)
                for need in module["needs"]:
                    self.assertIn(need, self.modules)
                for line in module["parts"]:
                    part = self.cat["parts"].get(line["part"])
                    self.assertIsNotNone(part, line["part"])
                    counted = [k for k in ("qty", "uses", "shared") if k in line]
                    self.assertEqual(len(counted), 1, f"{line['part']}: give one of qty, uses or shared")
                    if "qty" in line:
                        self.assertGreaterEqual(line["qty"], 1)
                    if "uses" in line:
                        self.assertLessEqual(set(line["uses"]), set(part.get("contains", {})))
                    if "shared" in line:
                        self.assertIs(line["shared"], True)
                for line in module["prints"]:
                    self.assertIn(line["print"], self.cat["prints"])
                    self.assertTrue(("qty" in line) != ("from_layout" in line),
                                    f"{line['print']}: give qty or from_layout")
                for counted in module.get("capacity", {}):
                    self.assertIn(counted, self.modules)

    def test_needs_have_no_loops(self):
        def visit(mid, path):
            self.assertNotIn(mid, path, " -> ".join(path + [mid]))
            for need in self.modules[mid]["needs"]:
                visit(need, path + [mid])

        for mid in self.modules:
            visit(mid, [])

    def test_every_pulled_in_module_is_needed(self):
        needed = {n for m in self.modules.values() for n in m["needs"]}
        for mid, module in self.modules.items():
            if module["role"] == "pulled-in":
                self.assertIn(mid, needed, f"{mid} is pulled in but nothing needs it")

    def test_every_part_and_print_is_used(self):
        used_parts = {line["part"] for m in self.modules.values() for line in m["parts"]}
        used_prints = {line["print"] for m in self.modules.values() for line in m["prints"]}
        self.assertEqual(set(self.cat["parts"]) - used_parts, set())
        self.assertEqual(set(self.cat["prints"]) - used_prints, set())

    def test_rule_ids_are_unique(self):
        ids = [r["id"] for r in self.cat["rules"]]
        self.assertEqual(len(ids), len(set(ids)))


class CatalogueIsPublicSafe(unittest.TestCase):
    def test_no_private_details(self):
        text = CATALOGUE.read_text(encoding="utf-8")
        for pattern in (r"ts\.net", r"/home/", r"\b192\.168\.", r"\b10\.\d+\.\d+\.\d+\b", r"@[\w.-]+\.\w+"):
            self.assertIsNone(re.search(pattern, text), pattern)


if __name__ == "__main__":
    unittest.main()
