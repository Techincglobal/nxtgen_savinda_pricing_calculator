import unittest
from unittest.mock import Mock, patch

import frappe
from nxtgen_savinda_pricing_calculator.api import quotation_bundle_fg as api


class TestQuotationBundleFG(unittest.TestCase):
    def setUp(self):
        self.session = patch.object(frappe, 'session', frappe._dict(user='cs@example.com'))
        self.session.start()
        self.addCleanup(self.session.stop)
        self.cs = Mock(name='cost_sheet')
        self.cs.name = 'CS-1'

    def test_legacy_calls_still_require_cost_sheet_write(self):
        api.require_bundle_write(self.cs)
        self.cs.check_permission.assert_called_once_with('write')

    def test_scope_applies_to_one_sheet_and_is_cleared_on_failure(self):
        other = Mock(); other.name = 'CS-2'
        with self.assertRaises(ValueError):
            with api._creation_scope(self.cs):
                api.require_bundle_write(self.cs)
                self.cs.check_permission.assert_not_called()
                api.require_bundle_write(other)
                other.check_permission.assert_called_once_with('write')
                raise ValueError('failed creation')
        api.require_bundle_write(self.cs)
        self.cs.check_permission.assert_called_once_with('write')

    def test_scope_cannot_authorize_another_user(self):
        with api._creation_scope(self.cs):
            frappe.session.user = 'another@example.com'
            api.require_bundle_write(self.cs)
        self.cs.check_permission.assert_called_once_with('write')

    def test_retry_reuses_existing_link_without_creating_item(self):
        from nxtgen_savinda_pricing_calculator.api import manufacturing
        component = frappe._dict(name='C-1', fg_item='FG-1')
        cs = frappe._dict(custom_bundle_components=[component])
        with patch.object(api, '_context', return_value=(Mock(), Mock(), cs)), patch.object(api, '_store_links') as store, patch.object(manufacturing, 'create_fg_item') as create:
            result = api.create('Q-1', 'ROW-1', 'C-1', {})
            self.assertEqual(result, dict(item_code='FG-1', reused=True))
            create.assert_not_called()
            store.assert_called_once()

    def test_foreign_component_rejected(self):
        with patch.object(api, '_context', return_value=(Mock(), Mock(), frappe._dict(custom_bundle_components=[]))), patch.object(frappe, 'throw', side_effect=frappe.ValidationError), patch.object(api, '_', side_effect=lambda s:s):
            with self.assertRaises(frappe.ValidationError):
                api.create('Q-1', 'ROW-1', 'FOREIGN', {})

    def test_failure_does_not_write_links(self):
        from nxtgen_savinda_pricing_calculator.api import manufacturing
        cs = frappe._dict(name='CS-1', custom_bundle_fg='', custom_bundle_components=[])
        quote, row = Mock(), frappe._dict(name='ROW-1')
        quote.name = 'Q-1'
        with patch.object(api, '_context', return_value=(quote,row,cs)), patch.object(api, '_store_links') as store, patch.object(manufacturing, 'create_fg_item', side_effect=ValueError('PL failure')):
            with self.assertRaises(ValueError):
                api.create('Q-1', 'ROW-1', 'bundle', {'item_name':'Box'})
            store.assert_not_called()
            self.assertIsNone(api._scope.get())

    def test_context_requires_quotation_write_before_source_access(self):
        quote = Mock()
        quote.check_permission.side_effect = [None, frappe.PermissionError()]
        with patch.object(frappe, 'get_doc', return_value=quote) as get_doc:
            with self.assertRaises(frappe.PermissionError):
                api._context('Q-1', 'ROW-1')
            self.assertEqual(get_doc.call_count, 1)

    def test_context_rejects_a_row_from_another_quotation(self):
        quote = Mock(docstatus=1, items=[])
        with patch.object(frappe, 'get_doc', return_value=quote) as get_doc, patch.object(frappe, 'has_permission'), patch.object(frappe, 'throw', side_effect=frappe.ValidationError), patch.object(api, '_', side_effect=lambda s:s):
            with self.assertRaises(frappe.ValidationError):
                api._context('Q-1', 'FOREIGN')
            self.assertEqual(get_doc.call_count, 1)
