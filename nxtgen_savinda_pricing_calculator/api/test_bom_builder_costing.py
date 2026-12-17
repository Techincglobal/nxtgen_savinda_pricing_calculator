"""BOM Builder opens the saved costing and recalculates only on request."""
import json
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import frappe

from nxtgen_savinda_pricing_calculator.api import bom_builder as builder, offset_calculator as calculator


class TestBuilderCosting(unittest.TestCase):
	def setUp(self):
		stack = ExitStack()
		self.addCleanup(stack.close)
		stack.enter_context(patch.object(frappe.local, "flags", frappe._dict(in_test=True), create=True))
		db = stack.enter_context(patch.object(frappe, "db", Mock()))
		db.get_value.return_value = ""
		self.cb = frappe._dict(item_qty=24000, pricing_type="Offset")
		stack.enter_context(patch.object(frappe, "get_doc", return_value=self.cb))
		stack.enter_context(patch.object(calculator, "_resolve_pl", return_value=""))
		stack.enter_context(patch.object(calculator, "_get_config", return_value={
			"offset_wastage_pct": .05, "offset_wastage_min": 500}))
		self.library = stack.enter_context(patch.object(builder, "_library_bom_inputs", return_value={}))
		self.form = dict(item_qty=24000, pricing_type="Offset", base_material="BOARD",
			no_of_ups=4, no_of_cuts=2, board_count_mode="Breakdown", breakdown_qtys=[6000, 18000])
		self.state = dict(form=self.form, sheet_overrides={"wastage": 111},
			calc_result={"sheet": dict(cut_sheet_qty=12000, wastage=111, req_cut_sheets=12111,
				full_sheet_qty=6056, cut_sheet_ups=2), "cost_rows": []})

	def load(self, qty, **options):
		self.cb.ui_state = json.dumps(self.state)
		return builder.get_bom_data("CB", qty, "FG", **options)

	def test_first_load_uses_costing_including_saved_waste_and_ink(self):
		self.state["selected_specs"] = [{"spec_name": "Printing", "machine_assignment": {
			"inks": [{"ink_name": "Blue"}]}}]
		self.state["calc_result"]["cost_rows"] = [dict(spec_name="Printing", cost_group="Material",
			selected_item_name="Blue", req_qty=7.25)]
		with patch.object(calculator, "calculate", side_effect=AssertionError("Unexpected recalculation")):
			result = self.load(48000)
		self.library.assert_not_called()
		self.assertEqual(result["mfg_qty"], 24000)
		self.assertEqual(result["sheet"], self.state["calc_result"]["sheet"])
		self.assertEqual(result["base_material_qty"], 6056)
		self.assertEqual(result["operations"][0]["output_qty"], 12111)
		self.assertEqual(result["operations"][0]["materials"][0]["qty"], 7.25)

	def test_recalculate_uses_original_ratios_and_rounds_each_run_separately(self):
		for qty, expected in [(24000, [6000, 18000]), (48000, [12000, 36000]),
				(24002, [6001, 18001]), (12000, [3000, 9000])]:
			with self.subTest(qty=qty):
				result = self.load(qty, recalculate="1")
				self.assertEqual(result["breakdown_qtys"], expected)
				self.assertEqual(sum(result["breakdown_qtys"]), qty)
				self.assertEqual(result["sheet"], calculator._calc_sheet(self.form, expected))
		self.assertEqual(self.load(24000, recalculate=1)["sheet"]["wastage"], 1000)
		self.assertEqual(self.load(48000, recalculate=1)["sheet"]["wastage"], 1400)

	def test_recompute_with_two_cut_sizes_and_legacy_splits(self):
		del self.form["board_count_mode"]
		self.form["breakdown_qtys"] = [8000] * 3
		result = self.load(30001, recalculate=1, overrides={"cut_sheet_l_2": 31, "cut_sheet_w_2": 20})
		self.assertEqual(result["breakdown_qtys"], [10001, 10000, 10000])
		self.assertEqual(result["sheet"]["sheet_calculation_method"], "Full Sheet First")
		self.assertEqual(result["sheet"]["wastage"], 1500)
		self.assertEqual(result["base_material_qty"], 8251)

	def test_required_mode_preserves_regular_wastage_override(self):
		self.form["board_count_mode"] = "Required"
		result = self.load(30000, recalculate=1)
		self.assertEqual(result["breakdown_qtys"], [])
		self.assertEqual(result["sheet"]["wastage"], 111)

	def test_legacy_offset_fields_and_missing_result(self):
		self.state["calc_result"] = None
		with patch.object(calculator, "calculate", side_effect=AssertionError("Unexpected recalculation")):
			self.assertTrue(self.load(5000)["needs_recalculation"])
			self.cb.update(full_sheet_qty=6500, cut_sheet_qty=12000, req_cut_sheets=13000, wastage=1000)
			self.assertEqual(self.load(5000)["base_material_qty"], 6500)

	def test_saved_flexo_area_is_used_for_film_and_bom_details(self):
		self.form.update(pricing_type="Flexo", reel_width_mm=300, product_length_mm=94)
		self.cb.pricing_type = "Flexo"
		self.form["base_material"] = ""
		self.state["calc_result"]["sheet"] = dict(ups=6, reel_length=400, reel_area=165, wastage_area=45)
		with patch.object(calculator, "_calc_flexo", side_effect=AssertionError("Unexpected recalculation")), \
				patch.object(builder.jt_api, "_cb_fields", return_value=self.cb):
			result = self.load(10000)
			values = builder._bom_calc_field_values("FG", "CB", {"_use_saved_costing": True}, 24000)
		self.assertEqual(result["base_material_qty"], 165)
		self.assertEqual(result["breakdown_qtys"], [])
		self.assertEqual(values["custom_required_reel_length_m"], 550)
