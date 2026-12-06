"""Synchronize sample completion from the linked standard Work Order."""
import frappe


def update_from_work_order(order, method=None):
 name = order.get("custom_npd_request")
 if not name or not order.get("custom_is_npd"):
  return
 npd = frappe.db.get_value("NPD Request", name,
  ["docstatus", "pricing_type", "sample_work_order", "sample_fg", "production_status"], as_dict=True)
 if not npd or npd.docstatus != 1 or npd.pricing_type == "GMG":
  return
 if npd.sample_work_order != order.name or npd.sample_fg != order.production_item:
  return
 printed = order.docstatus == 1 and order.status == "Completed"
 status = "Printed" if printed else "In Production" if order.docstatus == 1 else "Pending Production"
 if status != npd.production_status:
  frappe.db.set_value("NPD Request", name, {
   "production_status": status,
   "development_status": "Sample Completed" if printed else "In Development",
  })


def stock_work_order_update(entry, method=None):
 if entry.get("work_order"):
  update_from_work_order(frappe.get_doc("Work Order", entry.work_order))
