import unittest
from unittest.mock import Mock, patch

import frappe
from nxtgen_savinda_pricing_calculator.api.offset_calculator import get_inquiry_material_guidance


class TestComponentMaterialGuidance(unittest.TestCase):
    def setUp(self):
        if not hasattr(frappe.local, "flags"):
            frappe.local.flags = frappe._dict(in_test=False)
            self.addCleanup(lambda: delattr(frappe.local, "flags"))

    def documents(self):
        cs = frappe._dict(inquiry='OPP', pricing_list=[frappe._dict(item='CI')])
        opp = frappe._dict(custom_board='HEADER BOARD', custom_gift_box_types=[
            frappe._dict(name='ROW', material='LID BOARD', custom_no_of_colors=0)])
        ci = frappe._dict(inquiry_component_key='Gift Box:ROW', page_type='Lid', material='OLD BOARD', colour=4)
        for doc in (cs, opp, ci):
            doc.check_permission = Mock()
        return cs, opp, ci

    def test_component_material_and_zero_colour_override_header_guidance(self):
        docs = self.documents()
        with patch.object(frappe, 'get_doc', side_effect=docs), patch.object(frappe, 'db', Mock()) as db:
            db.get_value.return_value = None
            db.exists.return_value = False
            result = get_inquiry_material_guidance('CS', cost_item='CI')
        self.assertEqual(result['materials'], ['LID BOARD'])
        self.assertEqual(result['colour'], 0)
        self.assertNotIn('base_material', result)
        for doc in docs:
            doc.check_permission.assert_called_once_with('read')

    def test_deleted_component_uses_saved_cost_item_reference(self):
        docs = self.documents()
        docs[1].custom_gift_box_types = []
        with patch.object(frappe, 'get_doc', side_effect=docs), patch.object(frappe, 'db', Mock()) as db:
            db.get_value.return_value = None
            db.exists.return_value = False
            result = get_inquiry_material_guidance('CS', cost_item='CI')
        self.assertEqual(result['materials'], ['OLD BOARD'])
        self.assertEqual(result['colour'], 4)

    def test_foreign_cost_item_cannot_be_used(self):
        docs = self.documents()
        with patch.object(frappe, 'get_doc', side_effect=docs), patch.object(frappe, 'throw', side_effect=frappe.PermissionError), patch.object(frappe, '_', side_effect=lambda s:s):
            with self.assertRaises(frappe.PermissionError):
                get_inquiry_material_guidance('CS', cost_item='FOREIGN')
