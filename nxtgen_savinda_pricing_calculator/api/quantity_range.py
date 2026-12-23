"""Requested ranges are snapshots; numeric quantities remain calculation inputs."""
import math
import frappe
from frappe import _
from frappe.utils import flt

FIELDS = ('custom_quantity_type', 'custom_min_qty', 'custom_max_qty')


def is_range(doc):
    return doc.get('custom_quantity_type') == 'Range'


def validate_range(doc, quantity=None, label='Quantity'):
    if not is_range(doc):
        return
    low, high = flt(doc.get('custom_min_qty')), flt(doc.get('custom_max_qty'))
    if not all(math.isfinite(v) and v > 0 for v in (low, high)) or high < low:
        frappe.throw(_('{0}: enter positive minimum and maximum quantities; maximum cannot be less than minimum.').format(label))
    if quantity is not None and (not math.isfinite(flt(quantity)) or not low <= flt(quantity) <= high):
        frappe.throw(_('{0}: exact costing quantity must be between {1} and {2}.').format(label, low, high))


def snapshot(target, source):
    if not target.get('custom_quantity_type') and is_range(source):
        for key in FIELDS:
            target.set(key, source.get(key))


def inquiry_validate(doc, method=None):
    validate_range(doc, label=_('Inquiry'))
    for table in ('custom_breakdown', 'custom_pages', 'custom_gift_box_types', 'items'):
        for row in doc.get(table) or []:
            validate_range(row, label=_('Row {0}').format(row.idx))


def cost_item_validate(doc):
    if not doc.get('custom_quantity_type') and doc.get('inquiry'):
        opp = frappe.get_doc('Opportunity', doc.inquiry)
        opp.check_permission('read')
        # Components have their own quantity unit (pages/pieces); import handles scaling.
        if not doc.get('inquiry_component_key'):
            source = opp
            candidates = [r for r in opp.get('custom_breakdown') or [] if is_range(r)]
            selected = doc.get('custom_quantity_inquiry_row')
            if selected:
                source = next((r for r in opp.get('custom_breakdown') or [] if r.name == selected), None)
                if not source:
                    frappe.throw(_('Inquiry Quantity Row must belong to the linked Inquiry.'))
            elif len(candidates) == 1:
                source = candidates[0]
                doc.custom_quantity_inquiry_row = source.name
            elif len(candidates) > 1:
                frappe.throw(_('Select Inquiry Quantity Row to identify the requested range for this Cost Item.'))
            snapshot(doc, source)
    validate_range(doc, doc.get('item_qty') if flt(doc.get('item_qty')) else None, _('Cost Item'))


def cost_sheet_validate(doc):
    if not doc.get('custom_quantity_type') and doc.get('inquiry'):
        opp = frappe.get_doc('Opportunity', doc.inquiry)
        opp.check_permission('read')
        snapshot(doc, opp)
    validate_range(doc, label=_('Cost Sheet'))
    for row in doc.get('pricing_list') or []:
        if row.get('item') and not row.get('custom_quantity_type'):
            ci = frappe.get_doc('cost Item', row.item)
            snapshot(row, ci)
            if not ci.get('inquiry_component_key'):
                snapshot(row, doc)
        validate_range(row, row.get('qty') if flt(row.get('qty')) or doc.docstatus == 1 else None, _('Cost Sheet row {0}').format(row.idx))


def quotation_validate(doc):
    cs = None
    if doc.get('cost_sheet') and any(not r.get('custom_quantity_type') for r in doc.get('items') or []):
        cs = frappe.get_doc('Cost Sheet', doc.cost_sheet)
        # Only copy quantity metadata through this already-linked quotation.
    for row in doc.get('items') or []:
        if not row.get('custom_quantity_type') and cs:
            if row.get('custom_costing_bundle') == cs.name:
                snapshot(row, cs)
            else:
                matches = [r for r in cs.get('pricing_list') or [] if r.item == row.get('cost_item') and flt(r.qty) == flt(row.qty)]
                if len(matches) == 1:
                    snapshot(row, matches[0])
        validate_range(row, row.get('qty'), _('Quotation row {0}').format(row.idx))
    if any(is_range(r) for r in doc.get('items') or []):
        doc.custom_range_price_basis = 'Indicative'


def validate_calculation(form, calculation_name=None, cost_sheet=None):
    """The calculator cannot save an out-of-range quantity through its API."""
    if not calculation_name:
        return
    parents = frappe.get_all('Cost Item Calculation', filters={'calculation_breakdown': calculation_name}, pluck='parent')
    for parent in set(parents):
        ci = frappe.get_doc('cost Item', parent)
        ci.check_permission('read')
        validate_range(ci, form.get('item_qty'), _('Calculation quantity'))


def sales_order_validate(doc, method=None):
    if not doc.get('custom_savinda_quotation'):
        return
    quote = frappe.get_doc('Savinda Quotation', doc.custom_savinda_quotation)
    quote.check_permission('read')
    from nxtgen_savinda_pricing_calculator.api.gang_printing import is_gang_quote, selling_rows
    if is_gang_quote(quote):
        commercial = {r.name: r for r in selling_rows(quote)}
        for row in doc.items:
            source = commercial.get(row.get("custom_savinda_quotation_item"))
            if not source or source.finish_good != row.item_code:
                frappe.throw(_("Sales Order row {0} must reference its gang costing item.").format(row.idx))
            row.custom_gang_id = source.gang_id
            validate_range(source, row.qty, _("Sales Order row {0} confirmed quantity").format(row.idx))
        return
    ranged = [r for r in quote.items if is_range(r)]
    if not ranged:
        return
    for row in doc.items:
        source = next((r for r in quote.items if r.name == row.get('custom_savinda_quotation_item')), None)
        if source is None:
            matches = [r for r in ranged if r.get('finish_good') == row.item_code]
            if len(matches) == 1:
                source = matches[0]
            elif matches:
                frappe.throw(_('Row {0}: select the originating quotation quantity range.').format(row.idx))
        if source and is_range(source):
            validate_range(source, row.qty, _('Sales Order row {0} confirmed quantity').format(row.idx))
