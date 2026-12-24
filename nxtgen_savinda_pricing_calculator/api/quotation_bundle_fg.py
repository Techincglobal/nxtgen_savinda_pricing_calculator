"""Quotation-authorized bundle FG creation; no general Cost Sheet edit access."""
from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe import _

_scope = ContextVar("quotation_bundle_fg_scope", default=None)


def require_bundle_write(cost_sheet):
    """Existing APIs retain their permission gate outside this private scope."""
    if _scope.get() is None or _scope.get() != (frappe.session.user, cost_sheet.name):
        cost_sheet.check_permission("write")


@contextmanager
def _creation_scope(cost_sheet):
    token = _scope.set((frappe.session.user, cost_sheet.name))
    try:
        yield
    finally:
        _scope.reset(token)


def _context(quotation, quotation_item, lock=False):
    quote = frappe.get_doc("Savinda Quotation", quotation, for_update=lock)
    quote.check_permission("read")
    quote.check_permission("write")
    frappe.has_permission("Item", "create", throw=True)
    if quote.docstatus == 2:
        frappe.throw(_("Cannot create FGs for a cancelled quotation."))
    row = next((r for r in quote.items if r.name == quotation_item), None)
    if not row or not row.get("custom_costing_bundle") or row.custom_costing_bundle != quote.cost_sheet:
        frappe.throw(_("Select a bundle row belonging to this quotation and its linked Cost Sheet."))
    # Restricted source read: the quotation establishes access to this bundle's
    # technical data only. No costing amounts or editable Cost Sheet are returned.
    cs = frappe.get_doc("Cost Sheet", row.custom_costing_bundle, for_update=lock)
    if cs.docstatus != 1 or not cs.get("custom_quote_as_bundle"):
        frappe.throw(_("The linked bundle Cost Sheet must be submitted."))
    from nxtgen_savinda_pricing_calculator.api.costing_bundle import validate_bundle
    validate_bundle(cs)
    return quote, row, cs


def _entry(cs, component=None):
    from nxtgen_savinda_pricing_calculator.api.production_plan import (
        _pl_defaults_from_cost_item, _fg_item_group_default, _dept_for_pricing,
    )
    from nxtgen_savinda_pricing_calculator.api.costing_bundle import bundle_finishings
    if component:
        defaults = _pl_defaults_from_cost_item(component.cost_item)
        return dict(key=component.name, kind="Component", fg_item=component.fg_item or "",
            defaults=defaults)
    return dict(key="bundle", kind="Assembled Bundle", fg_item=cs.custom_bundle_fg or "",
        defaults=dict(item_name=cs.custom_bundle_name, item_group=_fg_item_group_default(cs.name),
            department=_dept_for_pricing(cs.pricing_type), stock_uom=cs.custom_bundle_uom or "Nos",
            pl_department=cs.pricing_type, pl_artwork_no=cs.get("artwork_no") or "",
            pl_artwork_version=cs.get("artwork_version") or "",
            pl_finishings=[{"process_name": name} for name in bundle_finishings(cs)]))


@frappe.whitelist()
def preview(quotation, quotation_item):
    from nxtgen_savinda_pricing_calculator.api.production_plan import _pl_field_schema, _fg_item_group_default
    quote, row, cs = _context(quotation, quotation_item)
    entries = [_entry(cs, c) for c in cs.custom_bundle_components] + [_entry(cs)]
    for entry in entries:
        entry["defaults"].setdefault("item_group", _fg_item_group_default(cs.name))
        entry["defaults"]["pl_customer"] = quote.get("customer") or ""
    return dict(entries=entries, pl_fields=_pl_field_schema(), is_flexo=cs.pricing_type == "Flexo")


def _store_links(quote, cs, component, item_code):
    # Narrow, authorized links only. Never save the Cost Sheet or alter its costs.
    if component:
        frappe.db.set_value(component.doctype, component.name, "fg_item", item_code, update_modified=False)
    else:
        if cs.get("custom_bundle_fg") != item_code:
            frappe.db.set_value("Cost Sheet", cs.name, "custom_bundle_fg", item_code)
        for row in quote.items:
            if row.get("custom_costing_bundle") != cs.name:
                continue
            if row.finish_good and row.finish_good != item_code:
                frappe.throw(_("A different FG is already linked to a bundle quotation row."))
            if not row.finish_good:
                frappe.db.set_value(row.doctype, row.name, "finish_good", item_code, update_modified=False)
        frappe.db.set_value("Savinda Quotation", quote.name, "modified", frappe.utils.now())


@frappe.whitelist(methods=["POST"])
def create(quotation, quotation_item, entry_key, values):
    from nxtgen_savinda_pricing_calculator.api.manufacturing import create_fg_item
    from nxtgen_savinda_pricing_calculator.api.production_plan import _PL_KEYS
    quote, row, cs = _context(quotation, quotation_item, lock=True)
    component = None
    if entry_key != "bundle":
        component = next((c for c in cs.custom_bundle_components if c.name == entry_key), None)
        if not component:
            frappe.throw(_("The selected component does not belong to this quotation's bundle."))
    existing = component.fg_item if component else cs.custom_bundle_fg
    if existing:
        _store_links(quote, cs, component, existing)
        return dict(item_code=existing, reused=True)
    values = frappe.parse_json(values)
    if not isinstance(values, dict):
        frappe.throw(_("FG details must be an object."))
    if values.get("existing_item"):
        item = frappe.get_doc("Item", values["existing_item"])
        item.check_permission("read")
        source = item.get("custom_cost_item") if component else item.get("custom_costing_bundle")
        expected = component.cost_item if component else cs.name
        if source != expected or item.get("has_variants") or not item.get("is_stock_item"):
            frappe.throw(_("Select a stock FG linked to this exact bundle or component Cost Item."))
        _store_links(quote, cs, component, item.name)
        quote.add_comment("Info", _("Linked existing bundle FG {0}.").format(item.name))
        return dict(item_code=item.name, reused=True)
    overrides = values.get("pl_overrides") or {}
    if not isinstance(overrides, dict):
        frappe.throw(_("Product Library details must be an object."))
    # Approval, provenance and ownership fields cannot be injected by the client.
    overrides = {k: v for k, v in overrides.items() if k in _PL_KEYS}
    overrides.update(quotation_no=quote.name, pricing_quotation_item=row.name)
    with _creation_scope(cs):
        result = create_fg_item(
            item_name=values.get("item_name"), description=values.get("description"),
            item_group=values.get("item_group"), department=values.get("department"),
            stock_uom=values.get("stock_uom") or "Nos",
            cost_item=component.cost_item if component else None,
            costing_bundle=None if component else cs.name,
            pl_overrides=overrides,
        )
    # Automatic assembly creation has already linked both the quotation and Cost Sheet.
    if result.get("approval_status") != "Approved":
        _store_links(quote, cs, component, result["item_code"])
    quote.add_comment("Info", _("Created {0} FG {1} from the bundle quotation.").format(
        _("component") if component else _("assembled"), result["item_code"]))
    return result
