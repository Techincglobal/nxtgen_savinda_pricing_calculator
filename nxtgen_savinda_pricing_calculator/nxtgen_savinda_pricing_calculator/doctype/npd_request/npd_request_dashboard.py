from frappe import _


def get_data():
	return {
		"fieldname": "custom_npd_request",
		"internal_links": {
			"Opportunity": "inquiry",
			"Item": "sample_fg",
			"BOM": "sample_bom",
			"Stock Entry": "gmg_stock_entry", "Work Order": "sample_work_order",
		},
		"transactions": [
			{"label": _("Source"), "items": ["Opportunity"]},
			{"label": _("Sample Manufacturing"), "items": ["Item", "BOM", "Work Order", "Stock Entry"]},
		],
	}
