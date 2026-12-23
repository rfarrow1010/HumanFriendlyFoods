"""Scoped regression gates for Foundation Foods coverage and Foundation record clean-up."""

import json
import re
import sys
import unittest
from pathlib import Path

from import_foundation_coverage import FOODS, cleaned_existing, generate
from import_meat_variants import REQUIRED


FOODS_DIR = Path(__file__).resolve().parent.parent / "Foods"
# Energy follows Atwater specific (958), then general (957), then analytical (208) factors;
# lamb's slightly negative carbohydrate-by-difference is stored as zero.
EXPECTED = {
    "ChickenThighWithSkin.json": {"calories": 192.792919, "fat": 13.35},
    "YellowfinTuna.json": {"calories": 101.8695, "protein": 24.7},
    "Haddock.json": {"calories": 74.0, "protein": 16.3},
    "GroundLamb.json": {"calories": 241.727079, "carbohydrates": 0.0},
}


def nutrients(food):
    return {n["name"]: n["amountPer100g"] for n in food["nutrients"]}


class FoundationCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.foods = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in FOODS_DIR.glob("*.json")}

    def test_foundation_foods_have_provenance_and_complete_macros(self):
        names = [food["name"].casefold() for food in self.foods.values()]
        self.assertEqual(len(names), len(set(names)))
        for fdc_id, (description, name, filename, attributes, portions) in FOODS.items():
            with self.subTest(name=name):
                food = self.foods[filename]
                self.assertEqual(food["name"], name)
                self.assertEqual(food["annotations"], ["foundation"])
                self.assertIn(f"{description} via Foundation Foods", food["sources"][0])
                self.assertTrue(food["sources"][0].endswith(f"/food/{fdc_id}"))
                sr_ids = [source[1] for source in portions if source[0] == "sr"]
                self.assertEqual([re.findall(r"/food/(\d+)$", s)[0] for s in food["sources"][1:]], sr_ids)
                self.assertEqual(food["attributes"], attributes)
                self.assertEqual(food["unitOptions"][0]["unitFullName"], "gram")
                self.assertTrue(all(unit["portionInGrams"] > 0 for unit in food["unitOptions"]))
                values = nutrients(food)
                self.assertLessEqual(REQUIRED, values.keys())
                self.assertGreater(values["calories"], 0)
                self.assertTrue(all(amount >= 0 for amount in values.values()))

    def test_energy_preference_and_negative_carbohydrate(self):
        for filename, expected in EXPECTED.items():
            with self.subTest(filename=filename):
                values = nutrients(self.foods[filename])
                for name, amount in expected.items():
                    self.assertEqual(values[name], amount)

    def test_annotations_match_primary_dataset(self):
        for filename, food in self.foods.items():
            with self.subTest(filename=filename):
                primary = food["sources"][0] if food["sources"] else ""
                if " via Foundation Foods" in primary:
                    self.assertIn("foundation", food["annotations"])
                elif " via SR Legacy" in primary:
                    self.assertNotIn("foundation", food["annotations"])

    def test_import_matches_sources_when_supplied(self):
        if not hasattr(self, "sources"):
            self.skipTest("FDC API snapshot, Foundation JSON and SR Legacy CSV archives not supplied")
        snapshot, foundation, sr_legacy = self.sources
        self.assertEqual(cleaned_existing(snapshot, foundation, sr_legacy, FOODS_DIR), {})
        for filename, food in generate(snapshot, foundation, sr_legacy, FOODS_DIR).items():
            self.assertEqual(food, self.foods[filename])


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[1].endswith(".json") and sys.argv[2].endswith(".zip"):
        FoundationCoverageTests.sources = tuple(Path(sys.argv.pop(1)) for _ in range(3))
    unittest.main()
