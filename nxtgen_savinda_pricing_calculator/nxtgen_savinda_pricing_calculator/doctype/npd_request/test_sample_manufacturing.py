"""Site-free behavioral tests; no production records or external calls."""
import unittest
from unittest.mock import Mock, patch

import frappe
from . import sample_manufacturing as sample
from .npd_request import NPDRequest
from . import npd_request as controller


class TestSampleManufacturing(unittest.TestCase):
	def setUp(self):
		if not hasattr(frappe.local, "flags"):
			frappe.local.flags = frappe._dict(in_test=False)
			self.addCleanup(lambda: delattr(frappe.local, "flags"))
		if not hasattr(frappe.local, 'db'):
			frappe.local.db = Mock()
			self.addCleanup(lambda: delattr(frappe.local, 'db'))
		self.doc = frappe._dict(name='NPD-TEST', company='Company', department='Printing', sample_uom='Nos', sample_qty=20,
			required_materials=[frappe._dict(idx=1, item_code='BOARD', uom='Sheet', qty=50),
				frappe._dict(idx=2, item_code='GLUE', uom='Kg', qty=0.5)], db_set=Mock())
		patch.object(sample, '_', side_effect=lambda text: text).start()
		patch.object(controller, '_', side_effect=lambda text: text).start()
		self.patch('throw', side_effect=frappe.ValidationError)
		self.values = self.patch('db.get_value', side_effect=self.value)
		self.patch('db.exists', side_effect=lambda dt, name: not (dt == 'Item' and name == 'NPD-NPD-TEST'))
		self.patch('db.sql', return_value=[frappe._dict()])
		self.patch('get_all', side_effect=self.all)
		self.conversion = patch.object(sample, 'material_conversion', return_value=1).start()
		patch('frappe.model.workflow.get_workflow_name', return_value=None).start()
		self.addCleanup(patch.stopall)

	def patch(self, path, **kwargs):
		return patch('frappe.' + path, **kwargs).start()

	def value(self, dt, name, fields, **kwargs):
		if dt == 'Company': return 'LKR'
		if dt == 'Department': return frappe._dict(name=name, company='Company', is_group=0)
		if dt == 'UOM': return name in ('Sheet', 'Nos')
		return None

	def all(self, dt, **kwargs):
		if dt == 'Item Group': return ['Raw Material', 'Paper']
		return [frappe._dict(name=r.item_code, disabled=0, is_stock_item=1, has_variants=0,
			stock_uom=r.uom, item_group='Paper') for r in self.doc.required_materials]

	def test_batch_quantities_are_not_multiplied(self):
		rows = sample.validate_batch(self.doc)
		self.assertEqual([r['qty'] for r in rows], [50, 0.5])
		self.assertTrue(all(r['do_not_explode'] for r in rows))
		# ERPNext scales material stock_qty by work_order_qty / BOM.quantity.
		self.assertEqual([r['qty'] * 20 / self.doc.sample_qty for r in rows], [50, 0.5])

	def test_invalid_sample_quantities(self):
		for qty in (0, -1, float('nan'), float('inf'), 1.5):
			self.doc.sample_qty = qty
			with self.subTest(qty=qty), self.assertRaises(frappe.ValidationError): sample.validate_batch(self.doc)

	def test_missing_materials_department_company_and_uom(self):
		for field, value in [('required_materials', []), ('department', None), ('company', None), ('sample_uom', None)]:
			old = self.doc[field]; self.doc[field] = value
			with self.subTest(field=field), self.assertRaises(frappe.ValidationError): sample.validate_batch(self.doc)
			self.doc[field] = old

	def test_material_quantity_and_conversion(self):
		self.doc.required_materials[0].qty = -1
		with self.assertRaises(frappe.ValidationError): sample.validate_batch(self.doc)
		self.doc.required_materials[0].qty = 50
		self.conversion.return_value = 0
		with self.assertRaises(frappe.ValidationError): sample.validate_batch(self.doc)
		self.conversion.return_value = 500
		rows = sample.validate_batch(self.doc)
		self.assertEqual(rows[0]['conversion_factor'], 500)
		self.assertEqual(rows[0]['qty'], 50)

	def test_reject_non_raw_disabled_and_non_stock(self):
		for field, value in [('item_group', 'Finished Goods'), ('disabled', 1), ('is_stock_item', 0), ('has_variants', 1)]:
			items = self.all('Item'); items[0][field] = value
			with patch.object(frappe, 'get_all', side_effect=lambda dt, **kw: ['Raw Material','Paper'] if dt == 'Item Group' else items):
				with self.subTest(field=field), self.assertRaises(frappe.ValidationError): sample.validate_batch(self.doc)

	def item(self, disabled=0):
		item = frappe._dict(name='SAMPLE-FG', stock_uom='Nos', custom_department='Printing', item_group='sample-fg', is_stock_item=1, disabled=disabled, add_comment=Mock(), reload=Mock())
		item.db_set = lambda values: item.update(values)
		return item

	def test_creates_submitted_single_level_bom(self):
		bom = Mock(name='BOM'); bom.name = 'BOM-SAMPLE'; bom.docstatus = 1
		with patch.object(sample, 'new_sample_item', return_value=self.item()) as create, patch.object(frappe, 'get_doc', return_value=bom) as get:
			sample.create_sample_manufacturing(self.doc)
			payload = get.call_args.args[0]
			self.assertEqual((payload['item'],payload['quantity'],payload['company']), ('SAMPLE-FG',20,'Company'))
			self.assertEqual([r['qty'] for r in payload['items']], [50,0.5])
			bom.insert.assert_called_once(); bom.submit.assert_called_once()
			self.assertEqual(self.doc.db_set.call_args.args[0]['sample_fg'], 'SAMPLE-FG')
			create.assert_called_once()

	def test_existing_bom_reused_and_revision_blocked(self):
		self.doc.sample_fg='SAMPLE-FG'; self.doc.sample_bom='BOM-SAMPLE'
		self.doc.sample_batch_signature=sample.batch_signature(self.doc)
		with patch.object(frappe, 'get_doc', return_value=frappe._dict(name='BOM-SAMPLE',docstatus=1,is_active=1,item='SAMPLE-FG')), patch.object(sample,'new_sample_item') as create:
			sample.create_sample_manufacturing(self.doc); sample.create_sample_manufacturing(self.doc)
			create.assert_not_called()
			self.doc.sample_qty=40
			with self.assertRaises(frappe.ValidationError): sample.create_sample_manufacturing(self.doc)

	def test_new_disabled_sample_is_enabled(self):
		item = self.item(disabled=1)
		sample.enable_npd_sample(item, self.doc)
		self.assertEqual(item.disabled, 0)
		item.add_comment.assert_called_once()

	def test_bom_failure_propagates_without_linking(self):
		bom=Mock(); bom.submit.side_effect=frappe.ValidationError('workflow denied')
		with patch.object(sample,'new_sample_item',return_value=self.item()), patch.object(frappe,'get_doc',return_value=bom):
			with self.assertRaises(frappe.ValidationError): sample.create_sample_manufacturing(self.doc)
		self.doc.db_set.assert_not_called()

	def test_sample_item_department_and_standard_insert(self):
		item=Mock(); item.meta.has_field.return_value=True
		self.values.side_effect=lambda dt,*a,**kw: 'PRINT' if dt=='Department' else 'SMP'
		with patch.object(frappe,'new_doc',return_value=item), patch.object(frappe.db,'get_default',return_value='Item Code'):
			sample.new_sample_item(self.doc)
		self.assertEqual(item.custom_department,'Printing')
		self.assertEqual(item.item_group,'sample-fg'); self.assertEqual(item.stock_uom,'Nos')
		item.insert.assert_called_once_with(ignore_permissions=True)

	def test_submit_only_through_approval(self):
		self.doc.workflow_state='Pending NPD Approval'
		with self.assertRaises(frappe.ValidationError): NPDRequest.before_submit(self.doc)

	def test_npd_fg_selection_does_not_read_cost_sheet(self):
		from nxtgen_savinda_pricing_calculator.api.production_plan import _npd_sample_fg_items
		self.doc.sample_fg='SAMPLE-FG'; self.doc.sample_bom='BOM-SAMPLE'; self.doc.cost_sheet='COMMERCIAL'
		with patch.object(frappe,'get_doc',side_effect=[self.item(),frappe._dict(name='BOM-SAMPLE',docstatus=1,is_active=1,item='SAMPLE-FG')]) as get:
			self.assertEqual(_npd_sample_fg_items(self.doc),[dict(item_code='SAMPLE-FG',qty=20,bom_no='BOM-SAMPLE')])
		self.assertEqual([c.args[0] for c in get.call_args_list], ['Item','BOM'])

	def test_npd_exemption_sets_existing_enabled_state(self):
		wf=frappe._dict(workflow_state_field='workflow_state',states=[
			frappe._dict(state='Draft',update_field='disabled',update_value='1',doc_status='0'),
			frappe._dict(state='Enabled',update_field='disabled',update_value='0',doc_status='0')])
		item = self.item(disabled=1)
		with patch('frappe.model.workflow.get_workflow_name',return_value='Item Verification'), patch.object(frappe,'get_cached_doc',return_value=wf):
			sample.enable_npd_sample(item, self.doc)
		self.assertEqual((item.disabled,item.workflow_state),(0,'Enabled'))
		item.item_group='Finished Goods'
		with self.assertRaises(frappe.ValidationError): sample.enable_npd_sample(item,self.doc)

	def test_intermediate_request_approval_cannot_be_skipped(self):
		doc=Mock(); doc.doctype='Material Request'
		wf=frappe._dict(states=[frappe._dict(state='Pending',doc_status='0'),frappe._dict(state='Approved',doc_status='1')])
		with patch('frappe.model.workflow.get_workflow_name',return_value='MR Approval'), patch.object(frappe,'get_cached_doc',return_value=wf), patch('frappe.model.workflow.get_transitions',return_value=[frappe._dict(action='Send',next_state='Pending')]):
			with self.assertRaises(frappe.ValidationError): sample.submit_with_workflow(doc)
		doc.submit.assert_not_called()

	def test_locked_links_prevent_stale_caller_creating_duplicate(self):
		locked=frappe._dict(sample_fg='SAMPLE-FG',sample_bom='BOM-SAMPLE',sample_batch_signature=sample.batch_signature(self.doc))
		self.doc.set=lambda field,value: self.doc.update({field:value})
		with patch.object(frappe.db,'sql',return_value=[locked]), patch.object(frappe,'get_doc',return_value=frappe._dict(docstatus=1,is_active=1,item='SAMPLE-FG')), patch.object(sample,'new_sample_item') as create:
			sample.create_sample_manufacturing(self.doc)
			create.assert_not_called()
		self.assertEqual(self.doc.sample_bom,'BOM-SAMPLE')

	def test_approval_does_not_create_material_request(self):
		with patch.object(sample,'create_sample_manufacturing') as create, patch('nxtgen_savinda_pricing_calculator.api.production_plan._create_npd_material_request') as mr:
			NPDRequest.on_submit(self.doc)
		create.assert_called_once_with(self.doc)
		mr.assert_not_called()

	def test_existing_sample_group_is_untouched(self):
		with patch.object(frappe,'new_doc') as new:
			sample.ensure_sample_group()
			new.assert_not_called()

	def test_manufacture_request_keeps_existing_automatic_submission(self):
		from nxtgen_savinda_pricing_calculator.api import production_plan as pp
		mr=Mock(); mr.name='MR-SAMPLE'; mr.meta.has_field.return_value=True
		with patch.object(pp,'_npd_sample_fg_items',return_value=[dict(item_code='SAMPLE-FG',qty=20)]), patch.object(frappe,'new_doc',return_value=mr), patch.object(frappe.db,'get_value',side_effect=lambda dt,*a,**kw: frappe._dict(name='EMP',employee_name='Requester') if dt == 'Employee' else 'SAMPLE-WH'), patch.object(pp,'today',return_value='2026-11-30'), patch.object(frappe,'session',frappe._dict(user='Approver')):
			self.assertEqual(pp._create_npd_material_request(self.doc),'MR-SAMPLE')
		mr.insert.assert_called_once_with(ignore_permissions=True)
		mr.submit.assert_called_once_with()
		row=mr.append.call_args.args[1]
		self.assertEqual((row['item_code'],row['qty']),('SAMPLE-FG',20))
		self.assertEqual(mr.company,'Company')
		self.assertEqual(mr.custom_requested_by,'EMP')
		self.assertEqual(mr.custom_employee_name,'Requester')

	def test_simple_npd_plan_does_not_require_subassemblies(self):
		from nxtgen_savinda_pricing_calculator.api.production_plan import validate_confirm_bom
		plan=frappe._dict(custom_ticket_type='NPD',custom_npd_request='NPD-TEST',workflow_state='Supply Chain Validation',
			get_doc_before_save=lambda: frappe._dict(workflow_state='BOM Validation'),
			po_items=[frappe._dict(item_code='SAMPLE-FG',bom_no='BOM-SAMPLE',planned_qty=20)],sub_assembly_items=[])
		self.doc.docstatus=1; self.doc.sample_fg='SAMPLE-FG'; self.doc.sample_bom='BOM-SAMPLE'
		with patch.object(frappe,'get_doc',return_value=self.doc):
			validate_confirm_bom(plan)
			plan.po_items[0].item_code='COMMERCIAL-FG'
			with self.assertRaises(frappe.ValidationError): validate_confirm_bom(plan)

	def test_interrupted_item_is_reused_and_enabled(self):
		item=self.item(disabled=1); item.name='NPD-NPD-TEST'; item.item_name='NPD Sample - NPD-TEST'; item.default_bom=None
		bom=Mock(); bom.name='BOM-SAMPLE'
		with patch.object(frappe.db,'exists',return_value=True), patch.object(frappe,'get_doc',side_effect=[item,bom]), patch.object(sample,'new_sample_item') as create:
			sample.create_sample_manufacturing(self.doc)
			create.assert_not_called()
		self.assertEqual(item.disabled,0)
		bom.submit.assert_called_once()
		self.assertEqual(self.doc.db_set.call_args.args[0]['sample_fg'],item.name)

	def test_direct_work_order_uses_sample_batch_and_bom(self):
		self.doc.docstatus=1; self.doc.workflow_state='Approved'
		self.doc.sample_fg='SAMPLE-FG'; self.doc.sample_bom='BOM-SAMPLE'
		self.doc.sample_batch_signature=sample.batch_signature(self.doc)
		self.doc.check_permission=Mock(); self.doc.reload=Mock()
		order=Mock(); order.name='WO-SAMPLE'
		with patch.object(frappe,'has_permission'), patch('nxtgen_savinda_pricing_calculator.api.production_plan._npd_sample_fg_items'), patch('erpnext.manufacturing.doctype.work_order.work_order.make_work_order',return_value=order) as make:
			result=NPDRequest.create_work_order(self.doc,'FG-WH','RAW-WH','WIP-WH')
		make.assert_called_once_with('BOM-SAMPLE','SAMPLE-FG',qty=20,company='Company',use_multi_level_bom=False)
		order.insert.assert_called_once_with(); order.submit.assert_not_called()
		self.assertEqual(order.fg_warehouse,'FG-WH')
		self.assertEqual(order.custom_is_npd,1)
		self.assertEqual(order.custom_npd_request,'NPD-TEST')
		self.assertEqual(result['work_order'],'WO-SAMPLE')
		self.doc.db_set.assert_called_once_with('sample_work_order','WO-SAMPLE')

	def test_work_order_requires_submitted_approval(self):
		self.doc.docstatus=0; self.doc.workflow_state='Draft'
		self.doc.check_permission=Mock(); self.doc.reload=Mock()
		with patch.object(frappe,'has_permission'), self.assertRaises(frappe.ValidationError):
			NPDRequest.create_work_order(self.doc,'FG-WH')

	def test_work_order_retry_reuses_link(self):
		self.doc.docstatus=1; self.doc.workflow_state='Approved'; self.doc.sample_work_order='WO-SAMPLE'
		self.doc.check_permission=Mock(); self.doc.reload=Mock()
		order=Mock();order.name='WO-SAMPLE';order.docstatus=0
		self.doc.sample_fg='SAMPLE-FG';order.production_item='SAMPLE-FG';order.company='Company';order.get.return_value=None
		with patch.object(frappe,'has_permission'), patch.object(frappe,'get_doc',return_value=order):
			self.assertEqual(NPDRequest.create_work_order(self.doc,'FG-WH'),{'work_order':'WO-SAMPLE','existing':True})
		order.insert.assert_not_called()
		order.db_set.assert_called_once_with({"custom_is_npd":1,"custom_npd_request":"NPD-TEST"})
