import math

import frappe
from frappe import _
from frappe.model.document import Document


def grace_quantity(value):
    try:
        qty = float(value or 0)
    except (TypeError, ValueError):
        qty = -1
    if not math.isfinite(qty) or qty < 0 or not qty.is_integer():
        frappe.throw(_("Pricing Rule Grace Qty must be a non-negative whole number."))
    return int(qty)


def automatic_pricing_grace():
    """None means manual mode. Enabled with zero grace still requires finite limits."""
    settings = frappe.db.get_singles_dict("Costing Configuration")
    if settings.get("automatic_pricing_and_fg_approval") in (1, "1"):
        return grace_quantity(settings.get("pricing_rule_grace_qty"))
    return None


class CostingConfiguration(Document):
    def validate(self):
        self.pricing_rule_grace_qty = grace_quantity(self.pricing_rule_grace_qty)
