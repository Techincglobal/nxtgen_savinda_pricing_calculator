"""Manual operations should charge for the sheet totals shown in the calculator."""
import unittest
from unittest.mock import patch

import frappe

from nxtgen_savinda_pricing_calculator.api import offset_calculator as api


class TestManualSheetCosts(unittest.TestCase):
    def calculate(self, unit, wastage=None, **changes):
        form = {"pricing_type": "Offset", "item_qty": 8000, "no_of_ups": 8, "no_of_cuts": 2}
        form.update(changes)
        payload = {
            "form": form,
            "sheet_overrides": {"wastage": wastage},
            "selected_specs": [{
                "spec_name": "Varnish",
                "machine_assignment": {
                    "manual_process": True, "manual_unit": unit, "manual_unit_cost": 2,
                },
            }],
        }
        config = {"offset_wastage_pct": 0.05, "offset_wastage_min": 500}
        with (
            patch.object(frappe.local, "flags", frappe._dict(in_test=True), create=True),
            patch.object(api, "_get_config", return_value=config),
            patch.object(api, "_resolve_pl", return_value=""),
        ):
            return api.calculate(payload)

    def test_manual_units(self):
        for unit, qty in (("Per Cut Sheet", 2500), ("Per Full Sheet", 1250),
                          ("Per Item", 8000), ("Fixed Amount", 1)):
            with self.subTest(unit=unit):
                result = self.calculate(unit)
                self.assertEqual(result["cost_rows"][0]["req_qty"], qty)
                self.assertEqual(result["group_totals"]["production"], qty * 2)

    def test_overridden_wastage_replaces_automatic_allowance(self):
        for waste, cuts, full in ((0, 2000, 1000), (101, 2101, 1051)):
            with self.subTest(wastage=waste):
                self.assertEqual(self.calculate("Per Cut Sheet", waste)["cost_rows"][0]["req_qty"], cuts)
                self.assertEqual(self.calculate("Per Full Sheet", waste)["cost_rows"][0]["req_qty"], full)

    def test_split_runs_round_up_independently(self):
        result = self.calculate("Per Full Sheet", item_qty=8, breakdown_qtys=[4, 4])
        self.assertEqual(result["sheet"]["req_cut_sheets"], 1002)
        self.assertEqual(result["cost_rows"][0]["req_qty"], 502)

    def test_two_sizes_include_whole_sheet_rounding(self):
        result = self.calculate("Per Cut Sheet", 101, cut_sheet_l_2=31, cut_sheet_w_2=20)
        self.assertEqual(result["cost_rows"][0]["req_qty"], 2102)
