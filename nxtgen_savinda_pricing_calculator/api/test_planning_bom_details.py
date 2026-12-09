import json
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import frappe

from nxtgen_savinda_pricing_calculator.api import planning_bom_details as api, production_plan


class TestPlanningBOMDetails(unittest.TestCase):
	def setUp(self):
		for key, value in (("db", Mock()), ("flags", frappe._dict(in_test=False))):
			if not hasattr(frappe.local, key):
				setattr(frappe.local, key, value)
				self.addCleanup(lambda key=key: delattr(frappe.local, key))
		self.bom = frappe._dict(name="BOM-NEW", item="FG", docstatus=1, is_active=1,
			custom_calculation_breakdown="CB-NEW", custom_pricing_type="Offset",
			custom_no_of_ups=8, custom_no_of_cuts=2, custom_cut_sheet_ups=4,
			custom_full_sheet_size="31 x 43", custom_cut_sheet_size="15.5 x 21.5",
			items=[frappe._dict(item_code="SFG", bom_no="BOM-CHILD")])
		self.child = frappe._dict(name="BOM-CHILD", items=[frappe._dict(item_code="NEW-PAPER")])
		self.stack = ExitStack()
		self.addCleanup(self.stack.close)
		self.stack.enter_context(patch.object(frappe, "get_doc", side_effect=lambda dt, name: self.bom if name == "BOM-NEW" else self.child))
		self.stack.enter_context(patch.object(frappe, "throw", side_effect=frappe.ValidationError))
		self.stack.enter_context(patch.object(frappe.db, "get_value", return_value="FG Name"))
		self.stack.enter_context(patch.object(frappe.db, "exists", return_value=True))
		self.stack.enter_context(patch.object(api.job_ticket, "_fg_context", return_value={"cost_item": "CI", "calculation_breakdown": "OLD-CB"}))
		self.cb = self.stack.enter_context(patch.object(api.job_ticket, "_cb_fields", return_value={
			"base_material": "OLD-PAPER", "ui_state": json.dumps({"form": {"no_of_ups": 2, "no_of_cuts": 1}})}))
		self.library_details = self.stack.enter_context(patch.object(api, "_flexo_library_details", return_value={"cylinder_teeth": "96", "up_margin_mm": 2.5, "core_size": "76 mm"}))
		self.stack.enter_context(patch.object(api, "_library_bom_inputs", return_value={"no_of_ups": 4, "full_sheet_l": 40, "full_sheet_w": 50}))
		self.stack.enter_context(patch.object(api, "_get_config", return_value={
			"offset_wastage_pct": .05, "offset_wastage_min": 100, "flexo_wastage": [(99, 20, .1)]}))

	def test_two_cut_sizes_recalculate_from_full_sheet_ups(self):
		self.bom.update(custom_cut_sheet_size_2="31 x 20", custom_no_of_ups=21)
		values = api.planning_row_details("FG", "BOM-NEW", 20000)
		self.assertEqual(values["required_cut_sheet_qty"], 1906)
		self.assertEqual(values["full_sheet_qty"], 1203)
		self.assertEqual(values["cut_sheet_qty"], 2406)


	def test_selected_offset_bom_overrides_library_and_old_costing(self):
		values = api.planning_row_details("FG", "BOM-NEW", 10000)
		self.cb.assert_called_once_with("CB-NEW")
		self.assertEqual((values["ups"], values["cuts"]), (8, 2))
		self.assertEqual((values["cut_sheet_qty"], values["wastage"], values["full_sheet_qty"]), (2625, 125, 1313))
		self.assertEqual(values["cut_sheet_size"], "15.5 x 21.5")
		self.assertEqual(values["full_sheet_size"], "31 x 43")
		self.assertEqual(values["base_material"], "NEW-PAPER")
		self.assertNotIn("exp_date", values)
		self.assertNotIn("batch_no", values)
		self.assertNotIn("cylinder_teeth", values)
		self.library_details.assert_not_called()

	def test_quantity_change_recalculates_sheet_counts(self):
		values = api.planning_row_details("FG", "BOM-NEW", 5000)
		self.assertEqual((values["cut_sheet_qty"], values["wastage"], values["full_sheet_qty"]), (1350, 100, 675))

	def test_flexo_selected_bom_controls_reel_geometry_and_fixed_setup(self):
		self.bom.update(custom_pricing_type="Flexo", custom_reel_width_mm=330, custom_reel_length_m=200,
			custom_required_reel_length_m=240, custom_base_item_qty=10000, custom_no_of_ups=4,
			custom_no_of_colors=3, custom_carton_size="70 x 80")
		values = api.planning_row_details("FG", "BOM-NEW", 10000, "Flexo")
		self.assertEqual((values["ups"], values["reel_width"], values["reel_length"]), (4, 330, 240))
		self.assertAlmostEqual(values["reel_area"], 79.2)
		self.assertEqual(values["size"], "70 x 80")
		self.assertEqual((values["cylinder_teeth"], values["up_margin_mm"], values["core_size"]), ("96", 2.5, "76 mm"))
		halved = api.planning_row_details("FG", "BOM-NEW", 5000, "Flexo")
		self.assertEqual(halved["reel_length"], 130)
		self.assertAlmostEqual(halved["reel_area"], 42.9)
		zero = api.planning_row_details("FG", "BOM-NEW", 0, "Flexo")
		self.assertEqual(zero["reel_area"], 0)

	def test_flexo_minimum_stays_fixed_when_planning_qty_changes(self):
		self.bom.update(custom_pricing_type="Flexo", custom_reel_width_mm=250,
			custom_reel_length_m=1000, custom_required_reel_length_m=1250,
			custom_base_item_qty=10000, custom_no_of_ups=4, custom_no_of_colors=4)
		with patch.object(api, "_get_config", return_value={"flexo_wastage": [(99, 150, .09)],
			"flexo_minimum_wastage": {99: 250}}):
			for qty, area in ((5000, 187.5), (10000, 312.5), (20000, 582.5), (100000, 2762.5)):
				with self.subTest(qty=qty):
					self.assertAlmostEqual(api.planning_row_details("FG", "BOM-NEW", qty, "Flexo")["reel_area"], area)

	def test_wrong_item_inactive_and_draft_boms_are_rejected(self):
		for field, value in (("item", "OTHER-FG"), ("is_active", 0), ("docstatus", 0)):
			original = self.bom[field]
			self.bom[field] = value
			with self.subTest(field=field), self.assertRaises(frappe.ValidationError):
				api.planning_row_details("FG", "BOM-NEW", 1000)
			self.bom[field] = original

	def test_legacy_bom_without_snapshot_keeps_library_costing_fallback(self):
		values = api.planning_row_details("FG", None, 1000)
		self.assertEqual(values["calculation_breakdown"], "OLD-CB")
		self.assertEqual(values["ups"], 4)
		self.assertEqual(values["base_material"], "OLD-PAPER")

	def test_base_material_can_have_its_own_bom_without_being_exploded_further(self):
		self.child["items"] = [frappe._dict(item_code="OLD-PAPER", bom_no="RAW-MATERIAL-BOM")]
		values = api.planning_row_details("FG", "BOM-NEW", 1000)
		self.assertEqual(values["base_material"], "OLD-PAPER")
		self.bom.custom_base_material = "REVIEWED-FILM"
		self.assertEqual(api.planning_row_details("FG", "BOM-NEW", 1000)["base_material"], "REVIEWED-FILM")

	def test_save_updates_matching_native_bom_reference_and_preserves_dates_qty(self):
		row = frappe._dict(fg_item="FG", bom_no="BOM-NEW", qty=10000, exp_date="2026-12-01", batch_no="BATCH")
		row.set = lambda key, value: row.__setitem__(key, value)
		native = frappe._dict(item_code="FG", bom_no="OLD-BOM", planned_qty=10000, sales_order_item="SO-ROW")
		ticket = frappe._dict(fg_item="FG", bom_no="OLD-BOM", qty=10000)
		doc = frappe._dict(docstatus=0, custom_pricing_type="Offset", custom_offset_planning=[row],
			po_items=[native], custom_ticket_items=[ticket])
		production_plan._refresh_manual_planning_rows(doc)
		self.assertEqual(row.ups, 8)
		self.assertEqual(native.bom_no, "BOM-NEW")
		self.assertEqual(ticket.bom_no, "BOM-NEW")
		self.assertEqual((row.exp_date, row.batch_no, native.planned_qty, native.sales_order_item),
			("2026-12-01", "BATCH", 10000, "SO-ROW"))

	def test_flexo_library_slit_takes_priority_with_bom_fallback(self):
		self.bom.update(custom_pricing_type="Flexo", custom_slit_width="BOM slit")
		self.library_details.return_value = {"slit_width": "Library slit"}
		self.assertEqual(api.planning_row_details("FG", "BOM-NEW", 1000, "Flexo")["slit_width"], "Library slit")
		self.library_details.return_value = {"slit_width": ""}
		self.assertEqual(api.planning_row_details("FG", "BOM-NEW", 1000, "Flexo")["slit_width"], "BOM slit")

	def test_flexo_save_keeps_reviewed_area_and_derives_length(self):
		for area, width, expected in ((150, 250, 600), (75, 250, 300), (0, 250, 0), (150, 0, 0)):
			old = frappe._dict(name="ROW", fg_item="FG", bom_no="BOM-NEW", qty=1000, reel_area=50, reel_width=250)
			row = frappe._dict(old)
			row.update(reel_area=area, reel_width=width)
			row.set = lambda key, value: row.__setitem__(key, value)
			doc = frappe._dict(docstatus=0, custom_pricing_type="Flexo", custom_flexo_planning=[row],
				get_doc_before_save=lambda: frappe._dict(custom_flexo_planning=[old]))
			with patch.object(api, "planning_row_details", return_value={"reel_area":99, "reel_width":330, "reel_length":300}):
				production_plan._refresh_manual_planning_rows(doc)
			self.assertEqual((row.reel_area, row.reel_width, row.reel_length), (area, width, expected))

	def test_flexo_quantity_change_recomputes_area_and_length(self):
		old = frappe._dict(name="ROW", fg_item="FG", bom_no="BOM-NEW", qty=1000)
		row = frappe._dict(old, qty=2000, reel_area=10, reel_width=250)
		row.set = lambda key, value: row.__setitem__(key, value)
		doc = frappe._dict(docstatus=0, custom_pricing_type="Flexo", custom_flexo_planning=[row],
			get_doc_before_save=lambda: frappe._dict(custom_flexo_planning=[old]))
		with patch.object(api, "planning_row_details", return_value={"reel_area":150, "reel_width":250}):
			production_plan._refresh_manual_planning_rows(doc)
		self.assertEqual((row.reel_area, row.reel_length), (150, 600))


	def test_consolidated_run_keeps_sheet_totals_on_first_row_after_save_and_refresh(self):
		rows = []
		for qty in (6000, 4000):
			row = frappe._dict(fg_item="FG", bom_no="BOM-NEW", qty=qty, consolidated_run=1)
			row.set = lambda key, value, row=row: row.__setitem__(key, value)
			rows.append(row)
		doc = frappe._dict(docstatus=0, custom_pricing_type="Offset", custom_offset_planning=rows)
		for force in (False, True):
			production_plan._refresh_manual_planning_rows(doc, force=force)
			self.assertEqual([(r.full_sheet_qty,r.cut_sheet_qty,r.wastage) for r in rows], [(1313,2625,125),(0,0,0)])
			self.assertEqual([(r.qty,r.ups,r.cuts) for r in rows], [(6000,8,2),(4000,8,2)])
		rows[1].qty=2000
		production_plan._refresh_manual_planning_rows(doc)
		self.assertEqual((rows[0].cut_sheet_qty,rows[1].cut_sheet_qty),(2100,0))

	def test_unchecked_rows_keep_individual_requirements(self):
		rows=[]
		for qty in (6000,4000):
			row=frappe._dict(fg_item="FG",bom_no="BOM-NEW",qty=qty)
			row.set=lambda key,value,row=row:row.__setitem__(key,value)
			rows.append(row)
		doc=frappe._dict(docstatus=0,custom_pricing_type="Offset",custom_offset_planning=rows)
		production_plan._refresh_manual_planning_rows(doc)
		self.assertEqual([r.cut_sheet_qty for r in rows],[1600,1100])
		self.assertEqual([r.wastage for r in rows],[100,100])


	def test_offset_manual_wastage_total_and_cuts(self):
		old=frappe._dict(fg_item="FG",bom_no="BOM-NEW",qty=1000,required_cut_sheet_qty=250,cut_sheet_qty=350,wastage=100,cuts=2)
		row=frappe._dict(old,cut_sheet_qty_includes_wastage=1)
		row.wastage=150
		values={}
		production_plan._preserve_offset_sheet_edits(row,old,values)
		self.assertEqual((values["required_cut_sheet_qty"],values["cut_sheet_qty"],values["full_sheet_qty"]),(250,400,200))
		row.wastage=100;row.cut_sheet_qty=501;row.cuts=4
		production_plan._preserve_offset_sheet_edits(row,old,values)
		self.assertEqual((values["required_cut_sheet_qty"],values["full_sheet_qty"]),(401,126))

	def test_material_request_total_does_not_add_wastage_twice(self):
		for row in (frappe._dict(cut_sheet_qty=250,wastage=100),frappe._dict(cut_sheet_qty=350,wastage=100,cut_sheet_qty_includes_wastage=1)):
			self.assertEqual(production_plan._offset_total_cut_sheets(row),350)


	def test_full_sheet_edit_reverses_cut_sheet_counts(self):
		old=frappe._dict(fg_item="FG",bom_no="BOM-NEW",qty=1000,required_cut_sheet_qty=250,
			cut_sheet_qty=350,wastage=100,cuts=2,full_sheet_qty=175)
		row=frappe._dict(old,cut_sheet_qty_includes_wastage=1,full_sheet_qty=200)
		values={}
		production_plan._preserve_offset_sheet_edits(row,old,values)
		self.assertEqual((values["full_sheet_qty"],values["cut_sheet_qty"],values["required_cut_sheet_qty"]),(200,400,300))
		row.full_sheet_qty=40
		with self.assertRaises(frappe.ValidationError):
			production_plan._preserve_offset_sheet_edits(row,old,values)
		row.full_sheet_qty=200.5
		with self.assertRaises(frappe.ValidationError):
			production_plan._preserve_offset_sheet_edits(row,old,values)
