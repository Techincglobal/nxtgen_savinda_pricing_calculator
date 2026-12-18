import unittest
from unittest.mock import patch

import frappe

from nxtgen_savinda_pricing_calculator.api import gang_printing as gang
from nxtgen_savinda_pricing_calculator.api.production_plan import _planning_base_material_requirements
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.utils.jinja import _ticket_gang_totals


def sample_run():
	sheet = dict(ups=2, reel_area=550.6562, wastage_area=160.1312, reel_length=1562.1,
		required_reel_length_m=2202.6248, bom_repeat_count=30000)
	return dict(id="G1", run=dict(key="run", quantities={"FRONT": 30000, "BACK": 30000}, sheet=sheet),
		fields=dict(custom_calculation_breakdown="TOGETHER", custom_reel_width_mm=250),
		data=dict(base_material="FILM", base_material_name="Film", base_material_uom="sqmt", base_material_qty=550.6562),
		total=60000, flexo=True)


class TestGangPrinting(unittest.TestCase):
	def setUp(self):
		self.group = sample_run()
		self.boms = [frappe._dict(name="B-" + fg, item=fg, **gang.fg_fields(self.group, fg)) for fg in ("FRONT", "BACK")]
		self.plan = frappe._dict(custom_pricing_type="Flexo", custom_flexo_planning=[
			frappe._dict(fg_item=b.item, bom_no=b.name, qty=30000, base_material="FILM", **gang.plan_values(b, 30000, True))
			for b in self.boms], po_items=[dict(item_code=b.item, bom_no=b.name, planned_qty=30000) for b in self.boms])
		p = patch.object(frappe, "throw", side_effect=frappe.ValidationError)
		p.start()
		self.addCleanup(p.stop)

	def test_layout_rejects_partial_or_impossible_shares(self):
		for qtys in ({"A": 1, "B": 0}, {"A": 25, "B": 75}, {"A": 49, "B": 49}, {"A": 100},
			{"A": 50.5, "B": 49.5}):
			with self.assertRaises(frappe.ValidationError):
				gang.allocation(["A", "B"], qtys, 100, 2)
		self.assertEqual(gang.allocation(["A", "B"], {"A": 25, "B": 75}, 100, 4)["B"], 75)

	def test_shared_waste_is_already_included_in_film(self):
		for row in self.plan.custom_flexo_planning:
			self.assertAlmostEqual(row.reel_area, 275.3281)
			self.assertAlmostEqual(row.custom_gang_wastage, 80.0656)
			self.assertAlmostEqual(row.reel_length, 1101.3124)
		self.assertEqual(_planning_base_material_requirements(self.plan), {"FILM": 550.6562})
		totals = _ticket_gang_totals(self.plan.custom_flexo_planning)[0]
		self.assertEqual(totals["qty"], 60000)
		self.assertAlmostEqual(totals["length"], 2202.6248)
		self.assertAlmostEqual(totals["wastage"], 160.1312)

	def test_partial_or_mismatched_run_cannot_be_released(self):
		with patch.object(frappe, "get_all", return_value=self.boms):
			gang.validate_plan(self.plan)
			self.plan.po_items[0]["planned_qty"] = 60000
			with self.assertRaises(frappe.ValidationError):
				gang.validate_plan(self.plan)
			self.plan.po_items[0]["planned_qty"] = 30000
			self.plan.custom_flexo_planning.pop()
			with self.assertRaises(frappe.ValidationError):
				gang.validate_plan(self.plan)

	def test_offset_odd_full_sheets_round_only_once(self):
		self.group.update(flexo=False)
		self.group["data"].update(base_material_qty=1501, base_material_uom="Sheet")
		self.group["run"]["sheet"] = dict(full_sheet_qty=1501, req_cut_sheets=3001, cut_sheet_qty=2501, wastage=500)
		rows = []
		for fg in ("FRONT", "BACK"):
			b = frappe._dict(gang.fg_fields(self.group, fg))
			rows.append(dict(base_material="BOARD", cuts=2, **gang.plan_values(b, 30000, False)))
		self.assertEqual(_planning_base_material_requirements({"custom_offset_planning": rows}), {"BOARD": 1501})
		self.assertEqual(sum(r["wastage"] for r in rows), 500)

	def test_bom_item_loader_keeps_front_and_back_as_separate_fg_demand(self):
		from unittest.mock import Mock
		from nxtgen_savinda_pricing_calculator.api import production_plan as pp
		doc = Mock(docstatus=0)
		doc.get.side_effect = {"custom_pricing_type": "Flexo", "custom_ticket_items": [
			dict(fg_item=b.item, qty=30000, bom_no=b.name) for b in self.boms]}.get
		with patch.object(frappe, "get_doc", return_value=doc), patch.object(frappe.db, "get_value", return_value=None), patch.object(
			frappe.db, "exists", return_value=True), patch.object(pp, "_bom_manufacturing_components") as expand:
			pp.add_bom_items_for_manufacture("PP")
		expand.assert_not_called()
		self.assertEqual([(c.args[1]["fg_item"], c.args[1]["qty"]) for c in doc.append.call_args_list],
			[("FRONT", 30000), ("BACK", 30000)])

	def test_recalculation_uses_combined_source_and_no_individual_library(self):
		from unittest.mock import Mock
		from nxtgen_savinda_pricing_calculator.api import bom_builder as bb
		data = dict(self.group["data"], pricing_type="Flexo", sheet=self.group["run"]["sheet"],
			drivers={"reel_width_mm": 250}, mfg_qty=60000, after_print_qty=2202.6248)
		item = frappe._dict(disabled=0, has_variants=0, stock_uom="Nos", is_stock_item=1)
		op = dict(input_item_code="FILM", input_uom="sqmt", input_qty=550.6562, output_qty=2202.6248)
		options = dict(id="G1", quantities={"FRONT": 30000, "BACK": 30000})
		with patch.object(frappe, "get_meta"), patch.object(frappe, "has_permission"), patch.object(
			frappe, "get_doc", return_value=Mock(docstatus=1)), patch.object(frappe.db, "get_value", return_value=item), patch.object(
			frappe.db, "exists", return_value=False), patch.object(bb, "get_bom_data", return_value=data) as fetch, patch.object(
			bb, "_bom_calc_field_values", return_value=self.group["fields"]):
			args = (["FRONT", "BACK"], options, 60000, "TOGETHER", {"_use_saved_costing": False}, [op])
			group = gang.prepare(*args)
			fetch.assert_called_once_with("TOGETHER", 60000, overrides={}, recalculate=1)
			self.assertEqual(group["run"]["quantities"], options["quantities"])
			op["input_qty"] = 275.3281
			with self.assertRaises(frappe.ValidationError):
				gang.prepare(*args)
