"""Select an existing calculation without changing historical document links."""
import json

import frappe
from frappe.utils import flt


def resolve_breakdown(cost_item, preferred=None):
	"""Use a completed calculation for legacy Cost Items with more than one link."""
	if not cost_item:
		return preferred or ""
	rows = frappe.db.sql("""
		SELECT cb.name, cb.unit_cost, cb.docstatus
		FROM `tabCost Item Calculation` link
		JOIN `tabCalculation Breakdown` cb ON cb.name = link.calculation_breakdown
		WHERE link.parent = %s AND link.parenttype = 'cost Item'
			AND link.parentfield = 'calculations'
		ORDER BY link.idx, link.name
	""", (cost_item,), as_dict=True)
	if not rows:
		return preferred or ""
	# A sole link may still be an unfinished draft that the user needs to open.
	active = [r for r in rows if r.docstatus != 2]
	if len(rows) == 1:
		return active[0].name if active else ""

	# Match the submitted Cost Sheet's completion rule using the actual CB cost.
	completed = [r.name for r in active if flt(r.unit_cost) > 0]
	if not completed:
		return ""
	if len(completed) == 1:
		return completed[0]

	# A material-only calculation may be priced but have no operation chain.
	# Only read the larger saved states when there are competing completed links.
	with_operations = set()
	for cb in frappe.get_all("Calculation Breakdown", filters={"name": ["in", completed]},
			fields=["name", "ui_state"]):
		try:
			state = json.loads(cb.ui_state or "{}")
		except (TypeError, ValueError):
			continue
		if isinstance(state, dict) and state.get("selected_specs"):
			with_operations.add(cb.name)
	candidates = [name for name in completed if name in with_operations] or completed
	return preferred if preferred in candidates else candidates[0]
