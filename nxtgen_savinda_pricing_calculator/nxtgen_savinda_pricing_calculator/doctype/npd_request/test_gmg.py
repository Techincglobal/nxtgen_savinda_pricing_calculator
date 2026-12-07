import unittest
from unittest.mock import Mock, patch
import frappe
from . import gmg


class TestGMG(unittest.TestCase):
 def test_total_batch_area_and_stock_units(self):
  for uom, expected in [('sqins',1200),('Square Inch',1200),('Square Meter',0.774192),('Meter',1.27)]:
   area,qty=gmg.consumption(frappe._dict(name='FILM',stock_uom=uom),50)
   self.assertEqual(area,1200)
   self.assertAlmostEqual(qty,expected)
   self.assertEqual(area*4.6,5520)

 def test_invalid_length(self):
  with patch.object(frappe,'throw',side_effect=ValueError):
   for length in [0,-1,float('inf'),float('nan')]:
    with self.assertRaises(ValueError):gmg.consumption(frappe._dict(stock_uom='Meter'),length)

 def test_roll_requires_conversion(self):
  with patch.object(gmg,'material_conversion',return_value=0),patch.object(frappe,'throw',side_effect=ValueError):
   with self.assertRaises(ValueError):gmg.consumption(frappe._dict(name='ROLL',stock_uom='Roll'),50)

 def test_handover_requires_submitted_stock(self):
  d=frappe._dict(gmg_stock_entry='SE',gmg_handover_on=None)
  with patch.object(gmg,'authorize'),patch.object(frappe.db,'get_value',return_value=0),patch.object(frappe,'throw',side_effect=ValueError):
   with self.assertRaises(ValueError):gmg.handover(d,'CS',5)

 def test_repack_retry_reuses_existing(self):
  d=frappe._dict(gmg_stock_entry='SE')
  se=Mock(docstatus=0);se.name='SE'
  with patch.object(gmg,'authorize'),patch.object(frappe,'has_permission'),patch.object(frappe,'get_doc',return_value=se):
   self.assertEqual(gmg.create_repack(d,'FILM',50,'RAW','FG'),{'stock_entry':'SE','existing':True})

 def test_stock_submit_checks_consumption(self):
  d=frappe._dict(name='NPD',docstatus=1,pricing_type='GMG',company='CO',gmg_material='FILM',sample_fg='FG',sample_qty=5,gmg_length=50)
  d.reload=Mock();d.db_set=Mock()
  se=frappe._dict(name='SE',purpose='Repack',company='CO')
  se['items']=[frappe._dict(item_code='FILM',s_warehouse='RAW',t_warehouse=None,transfer_qty=1.27),frappe._dict(item_code='FG',s_warehouse=None,t_warehouse='FG',transfer_qty=5)]
  # _dict.items is a method, so use an object for child-table attribute access.
  entry=Mock(name='SE',purpose='Repack',company='CO',items=se['items'])
  entry.get.return_value = 'NPD'
  with patch.object(frappe.db,'get_value',return_value='NPD'),patch.object(frappe.db,'sql'),patch.object(frappe,'get_doc',side_effect=[d,frappe._dict(stock_uom='Meter')]):
   gmg.stock_event(entry,'on_submit')
  d.db_set.assert_called_once_with({'gmg_status':'Printed','production_status':'Printed','development_status':'Sample Completed'})
