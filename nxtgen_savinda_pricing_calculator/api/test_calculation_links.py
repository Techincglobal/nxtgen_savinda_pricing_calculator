"""Cost Sheet submission and automatic selection on previously submitted sheets."""
import unittest
from unittest.mock import Mock, patch

import frappe

from nxtgen_savinda_pricing_calculator.api import bom_builder, calculation_links
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.cost_sheet.cost_sheet import CostSheet
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.savinda_quotation.savinda_quotation import get_quotation_cost_item


class TestCostSheetBreakdowns(unittest.TestCase):
	def setUp(self):
		self.sheet = frappe._dict(pricing_list=[
			frappe._dict(item="LID", idx=1), frappe._dict(item="TRAY", idx=2),
		])

	def test_multiple_links_block_submission_even_if_one_cost_is_zero(self):
		links = [frappe._dict(parent="TRAY", calculation_breakdown=cb, unit_cost=cost)
			for cb, cost in [("EMPTY", 0), ("COMPLETE", 5)]]
		with patch.object(frappe, "get_all", return_value=links), \
				patch.object(frappe, "throw", side_effect=frappe.ValidationError) as error:
			with self.assertRaises(frappe.ValidationError):
				CostSheet.before_submit(self.sheet)
			message = error.call_args.args[0]
			for text in ("row 2", "TRAY", "EMPTY", "COMPLETE"):
				self.assertIn(text, message)
			self.assertNotIn("LID", message)

	def test_separate_items_can_share_one_calculation(self):
		links = [frappe._dict(parent=row.item, calculation_breakdown="SHARED")
			for row in self.sheet.pricing_list]
		with patch.object(frappe, "get_all", return_value=links):
			CostSheet.before_submit(self.sheet)


class TestLegacyBreakdowns(unittest.TestCase):
	def setUp(self):
		self.db = Mock()
		self.db.sql.return_value = [
			frappe._dict(name="EMPTY", docstatus=1, unit_cost=0),
			frappe._dict(name="CANCELLED", docstatus=2, unit_cost=8),
			frappe._dict(name="COMPLETE", docstatus=1, unit_cost=0.7652),
		]
		db = patch.object(frappe, "db", self.db)
		db.start()
		self.addCleanup(db.stop)

	def test_empty_and_cancelled_links_are_skipped(self):
		for preferred in ("EMPTY", "CANCELLED", "", None):
			self.assertEqual(calculation_links.resolve_breakdown("CI", preferred), "COMPLETE")
		self.db.sql.return_value.pop()
		self.assertEqual(calculation_links.resolve_breakdown("CI"), "")

	def test_sole_draft_remains_accessible(self):
		self.db.sql.return_value = [frappe._dict(name="DRAFT", docstatus=0, unit_cost=0)]
		self.assertEqual(calculation_links.resolve_breakdown("CI"), "DRAFT")

	def test_operations_then_valid_selection_then_order(self):
		self.db.sql.return_value = [frappe._dict(name=name, docstatus=1, unit_cost=4)
			for name in ("MATERIAL", "A", "B")]
		states = [frappe._dict(name=name, ui_state='{"selected_specs":[{"spec_name":"Print"}]}')
			for name in ("B", "A")]
		states.append(frappe._dict(name="MATERIAL", ui_state="{}"))
		with patch.object(frappe, "get_all", return_value=states):
			self.assertEqual(calculation_links.resolve_breakdown("CI", "B"), "B")
			self.assertEqual(calculation_links.resolve_breakdown("CI", "MATERIAL"), "A")
			self.assertEqual(calculation_links.resolve_breakdown("CI"), "A")

	def test_quotation_loading_and_builder_ignore_empty_first_link(self):
		ci = frappe._dict(calculations=[{"calculation_breakdown": "EMPTY"}, {"calculation_breakdown": "COMPLETE"}])
		with patch("frappe.client.get", return_value=ci):
			self.assertEqual(get_quotation_cost_item.__wrapped__("CI")["quotation_breakdown"], "COMPLETE")
		row = frappe._dict(cost_item="CI", finish_good="FG", qty=1000000, calculation_breakdown="EMPTY")
		doc = Mock(customer_name="Customer", items=[row])
		self.db.get_value.side_effect = ["Product", "CI"]
		with patch.object(frappe, "get_doc", return_value=doc), patch.object(frappe, "get_all", return_value=[]):
			result = bom_builder.get_bom_context.__wrapped__("Savinda Quotation", "SQ")
		self.assertEqual(result["fg_items"][0]["calculation_breakdown"], "COMPLETE")
		self.assertEqual(row.calculation_breakdown, "EMPTY")
		self.db.set_value.assert_not_called()
