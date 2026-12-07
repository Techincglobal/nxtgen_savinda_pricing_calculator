"""GMG actual consumption through standard Repack; no dispatch or automatic posting."""
import math
import frappe
from frappe import _
from frappe.utils import flt, now
from .sample_manufacturing import positive, validate_batch, new_sample_item, enable_npd_sample, material_conversion

PROTECTED = ('gmg_area', 'gmg_rate', 'gmg_cost', 'gmg_stock_entry', 'gmg_status',
 'gmg_recipient', 'gmg_sheets', 'gmg_handover_by', 'gmg_handover_on', 'gmg_handover_remarks')


def validate_changes(doc):
 old = doc.get_doc_before_save()
 for field in PROTECTED:
  if doc.get(field) != (old.get(field) if old else None) and (doc.get(field) or (old and old.get(field))):
   frappe.throw(_('{0} is managed by GMG actions.').format(field))
 if old and old.get('sample_fg') and old.pricing_type == 'GMG':
  if any(doc.get(f) != old.get(f) for f in ('pricing_type','sample_qty','sample_uom','company','department')):
   frappe.throw(_('Cancel/amend the NPD to revise the approved GMG sample.'))
 if doc.pricing_type == 'GMG':
  doc.gmg_width = 24
  if flt(doc.get('gmg_length')) < 0 or not math.isfinite(flt(doc.get('gmg_length'))):
   frappe.throw(_('Actual length cannot be negative or non-finite.'))


def validate_approval(doc):
 validate_batch(doc, require_materials=False)
 if frappe.db.get_value('Company', doc.company, 'default_currency') != 'LKR':
  frappe.throw(_('GMG printing charges currently require an LKR company.'))


def create_fg(doc):
 frappe.db.sql('select name from `tabNPD Request` where name=%s for update', doc.name)
 linked = frappe.db.get_value('NPD Request', doc.name, 'sample_fg')
 if linked:
  doc.sample_fg = linked
  return
 validate_approval(doc)
 item = new_sample_item(doc)
 enable_npd_sample(item, doc)
 doc.db_set({'sample_fg':item.name, 'gmg_width':24, 'gmg_status':'Pending Printing'})


def authorize(doc):
 doc.check_permission('write')
 if frappe.session.user != 'Administrator' and not set(frappe.get_roles()).intersection({'Pre-Print Team','System Manager'}):
  frappe.throw(_('Pre-Print Team permission is required.'), frappe.PermissionError)
 frappe.db.sql('select name from `tabNPD Request` where name=%s for update', doc.name)
 doc.reload()
 if doc.pricing_type != 'GMG' or doc.docstatus != 1 or doc.workflow_state != 'Approved' or not doc.sample_fg:
  frappe.throw(_('Approve the GMG NPD and create its sample FG first.'))


def consumption(item, length):
 length = positive(length, _('Actual Total Length'))
 area = length * 24
 uom = item.stock_uom.strip().lower()
 if uom in ('square inch','square inches','sqi','sqins'): qty = area
 elif uom in ('square meter','square metre','sqmt','m2','m²'): qty = area * 0.00064516
 elif uom in ('meter','metre','m'): qty = length * 0.0254
 else:
  factor = material_conversion(item, 'sqins') or material_conversion(item, 'Square Inch')
  if factor <= 0 or not math.isfinite(factor):
   frappe.throw(_('Configure Square Inch to stock UOM conversion on material {0}.').format(item.name))
  qty = area * factor
 return area, qty


def create_repack(doc, material, length, source_warehouse, target_warehouse):
 authorize(doc)
 frappe.has_permission('Stock Entry','create',throw=True)
 if doc.gmg_stock_entry:
  existing = frappe.get_doc('Stock Entry',doc.gmg_stock_entry)
  existing.check_permission('read')
  if existing.docstatus != 2:
   return {'stock_entry':existing.name, 'existing':True}
 item = frappe.get_doc('Item',material); item.check_permission('read')
 groups = frappe.get_all('Item Group',filters={'name':['descendants of (inclusive)','Raw Material']},pluck='name')
 if item.disabled or not item.is_stock_item or item.has_variants or item.item_group not in groups:
  frappe.throw(_('Select an enabled stock material under Raw Material.'))
 for warehouse in (source_warehouse,target_warehouse):
  if not warehouse or not frappe.db.exists('Warehouse',{'name':warehouse,'company':doc.company,'disabled':0,'is_group':0}):
   frappe.throw(_('Select enabled source and target warehouses belonging to the NPD company.'))
 fg = frappe.get_doc('Item',doc.sample_fg)
 if fg.disabled or not fg.is_stock_item or fg.stock_uom != doc.sample_uom or fg.item_group != 'sample-fg':
  frappe.throw(_('The sample FG must be enabled with the approved Sample UOM.'))
 area,qty = consumption(item,length)
 if not frappe.db.exists('UOM', 'sqins'):
  frappe.throw(_('Run app migration to install the sqins UOM before creating GMG consumption.'))
 rate = positive(frappe.db.get_single_value('Costing Configuration','gmg_rate_per_sqi'),_('GMG Rate per SQI'))
 se = frappe.get_doc({'doctype':'Stock Entry','stock_entry_type':'Repack','company':doc.company,'custom_npd_request':doc.name,
  'remarks':_('GMG sample consumption for NPD {0}. Printing charge is recorded on NPD, not added to stock valuation.').format(doc.name),
  'items':[{'item_code':material,'s_warehouse':source_warehouse,'qty':area,'uom':'sqins','stock_uom':item.stock_uom,'conversion_factor':qty/area},
           {'item_code':fg.name,'t_warehouse':target_warehouse,'qty':doc.sample_qty,'uom':fg.stock_uom,'stock_uom':fg.stock_uom,'conversion_factor':1,'is_finished_item':1}]})
 se.insert()
 doc.db_set({'gmg_material':material,'gmg_length':flt(length),'gmg_width':24,'gmg_area':area,'gmg_rate':rate,'gmg_cost':round(area*rate,2),
  'gmg_stock_entry':se.name,'gmg_status':'Pending Stock Submission','gmg_recipient':None,'gmg_sheets':0,'gmg_handover_by':None,'gmg_handover_on':None,'gmg_handover_remarks':None})
 return {'stock_entry':se.name,'existing':False}


def stock_event(entry, method=None):
 name = frappe.db.get_value('NPD Request',{'gmg_stock_entry':entry.name},'name')
 if not name:return
 doc = frappe.get_doc('NPD Request',name)
 frappe.db.sql('select name from `tabNPD Request` where name=%s for update',name)
 doc.reload()
 if method == 'on_cancel':
  if doc.gmg_handover_on:frappe.throw(_('GMG samples have been handed over. Reverse the handover through an approved correction process before cancelling stock.'))
  doc.db_set({'gmg_status':'Pending Printing','production_status':'Pending Printing','development_status':'In Development'});return
 if not entry.get('custom_npd_request'):
  entry.custom_npd_request = doc.name
 if entry.get('custom_npd_request') != doc.name:
  frappe.throw(_('The Repack NPD link must match its source NPD.'))
 if doc.docstatus != 1 or doc.pricing_type != 'GMG':frappe.throw(_('The linked GMG NPD must remain approved.'))
 item = frappe.get_doc('Item',doc.gmg_material)
 _,qty = consumption(item,doc.gmg_length)
 inputs=[r for r in entry.items if r.s_warehouse];outputs=[r for r in entry.items if r.t_warehouse]
 if entry.purpose != 'Repack' or entry.company != doc.company or len(entry.items)!=2 or len(inputs)!=1 or len(outputs)!=1:
  frappe.throw(_('Keep this GMG entry as a two-line Repack for the NPD company.'))
 for row,code,expected in [(inputs[0],doc.gmg_material,qty),(outputs[0],doc.sample_fg,doc.sample_qty)]:
  if row.item_code != code or abs(flt(row.transfer_qty)-flt(expected))>0.000001:
   frappe.throw(_('GMG material/output quantities must match the NPD. Cancel the draft and recreate to change actual length.'))
 if method == 'on_submit':doc.db_set({'gmg_status':'Printed','production_status':'Printed','development_status':'Sample Completed'})


def handover(doc,recipient,sheets,remarks=None):
 authorize(doc)
 if doc.gmg_handover_on:return {'status':'Handed Over'}
 if not doc.gmg_stock_entry or frappe.db.get_value('Stock Entry',doc.gmg_stock_entry,'docstatus')!=1:
  frappe.throw(_('Submit the GMG Repack before confirming handover.'))
 if not (recipient or '').strip():frappe.throw(_('Enter the handover recipient.'))
 sheets=positive(sheets,_('Sheets Handed Over'))
 if sheets%1:frappe.throw(_('Sheets Handed Over must be a whole number.'))
 doc.db_set({'gmg_recipient':recipient.strip(),'gmg_sheets':sheets,'gmg_handover_by':frappe.session.user,'gmg_handover_on':now(),
  'gmg_handover_remarks':remarks or '', 'gmg_status':'Handed Over'})
 doc.add_comment('Info',_('GMG sheets handed over to {0}.').format(recipient))
 return {'status':'Handed Over'}


def revise(doc, reason):
 authorize(doc)
 if not (reason or '').strip():frappe.throw(_('Enter a correction reason.'))
 if doc.gmg_handover_on:
  if frappe.session.user!='Administrator' and 'System Manager' not in frappe.get_roles():
   frappe.throw(_('System Manager is required to reverse a handover.'),frappe.PermissionError)
  doc.db_set({'gmg_handover_on':None,'gmg_handover_by':None,'gmg_recipient':None,'gmg_sheets':0,'gmg_handover_remarks':None,'gmg_status':'Printed'})
 elif doc.gmg_stock_entry:
  entry=frappe.get_doc('Stock Entry',doc.gmg_stock_entry)
  if entry.docstatus==1:frappe.throw(_('Cancel the submitted Repack using its standard cancellation action before revising consumption.'))
  if entry.docstatus==0:
   entry.check_permission('delete')
   doc.db_set('gmg_stock_entry',None)
   frappe.delete_doc('Stock Entry',entry.name)
  doc.db_set('gmg_status','Pending Printing')
 doc.add_comment('Info',_('GMG correction: {0}').format(reason))
 return {'status':doc.gmg_status}


def setup_defaults():
 """Seed GMG defaults without replacing existing settings or UOMs."""
 if not frappe.db.exists("UOM", "sqins"):
  frappe.get_doc({"doctype":"UOM", "uom_name":"sqins", "must_be_whole_number":0}).insert()
 if frappe.db.get_singles_dict('Costing Configuration').get('gmg_rate_per_sqi') in (None, ''):
  frappe.db.set_single_value('Costing Configuration','gmg_rate_per_sqi',4.6)
