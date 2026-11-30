import unittest
from unittest.mock import Mock, patch

import frappe
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.npd_request.npd_request import NPDRequest


class TestNPDInquirySize(unittest.TestCase):
    def document(self, **values):
        return frappe._dict(company='Company', inquiry='OPP-1', created_by_name='User', created_on='2026-11-29',
                            finishing_details=[{'finishing': 'CUTTING'}], **values)

    def test_all_types_copy_inquiry_dimensions(self):
        for pricing_type in ('Offset', 'Flexo', 'Digital'):
            with self.subTest(pricing_type=pricing_type):
                doc = self.document(pricing_type=pricing_type, size='')
                inquiry = frappe._dict(custom_dimensions=' 95 X 31 mm ', custom_board='300 GSM BOARD', check_permission=Mock())
                with patch.object(frappe, 'get_doc', return_value=inquiry):
                    NPDRequest.before_insert(doc)
                self.assertEqual(doc.size, '95 X 31 mm')
                self.assertEqual(doc.material, '300 GSM BOARD')
                inquiry.check_permission.assert_called_once_with('read')

    def test_explicit_sample_size_is_preserved(self):
        doc = self.document(size='Sample-specific size')
        with patch.object(frappe, 'get_doc', return_value=frappe._dict(check_permission=Mock())):
            NPDRequest.before_insert(doc)
        self.assertEqual(doc.size, 'Sample-specific size')

    def test_missing_inquiry_dimensions_remain_blank(self):
        doc = self.document(size='')
        with patch.object(frappe, 'get_doc', return_value=frappe._dict(check_permission=Mock())):
            NPDRequest.before_insert(doc)
        self.assertEqual(doc.size, '')

    def test_user_company_default_on_creation(self):
        doc = self.document(); doc.company = None
        with patch.object(frappe.defaults, 'get_user_default', return_value='User Company'), patch.object(frappe, 'get_doc', return_value=frappe._dict(check_permission=Mock())):
            NPDRequest.before_insert(doc)
        self.assertEqual(doc.company, 'User Company')

    def test_global_company_default_on_creation(self):
        doc = self.document(); doc.company = None
        db = Mock(); db.get_single_value.return_value = 'Global Company'
        with patch.object(frappe, 'db', db), patch.object(frappe.defaults, 'get_user_default', return_value=None), patch.object(frappe, 'get_doc', return_value=frappe._dict(check_permission=Mock())):
            NPDRequest.before_insert(doc)
        self.assertEqual(doc.company, 'Global Company')
        db.get_single_value.assert_called_once_with('Global Defaults', 'default_company')

    def test_explicit_company_is_preserved(self):
        doc = self.document()
        with patch.object(frappe.defaults, 'get_user_default') as default, patch.object(frappe, 'get_doc', return_value=frappe._dict(check_permission=Mock())):
            NPDRequest.before_insert(doc)
        self.assertEqual(doc.company, 'Company')
        default.assert_not_called()
