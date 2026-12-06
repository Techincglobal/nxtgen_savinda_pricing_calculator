// Copyright (c) 2026, Techincglobal.com and contributors
// NPD Request — new-product request: create FG items, confirm BOM, create Production Plan.

frappe.ui.form.on("NPD Request", {
	setup(frm) {
		frm.set_query("department", () => ({filters: {is_group: 0, company: frm.doc.company}}));
		frm.set_query("item_code", "required_materials", function () {
			return {filters: {
				item_group: ["descendants of (inclusive)", "Raw Material"],
				disabled: 0, is_stock_item: 1, has_variants: 0,
			}};
		});
	},
	refresh(frm) {
		if (frm.doc.pricing_type === "GMG") add_gmg_actions(frm);
		if (frm.doc.inquiry && frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Fetch Inquiry Finishings"), function () {
				const fetch = function () {
					frappe.call({
						method: "nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.npd_request.npd_request.get_inquiry_finishings",
						args: {inquiry: frm.doc.inquiry}, freeze: true,
						callback: function (r) {
							frm.clear_table("finishing_details");
							(r.message || []).forEach(row => frm.add_child("finishing_details", row));
							frm.set_value("finishings", [...new Set((r.message || []).map(row => row.finishing))].join(", "));
							frm.refresh_field("finishing_details");
							frm.dirty();
						}
					});
				};
				if ((frm.doc.finishing_details || []).length || frm.doc.finishings) {
					frappe.confirm(__("Replace the current finishings with the Inquiry finishings?"), fetch);
				} else { fetch(); }
			}, __("Actions"));
		}
		if (frm.is_new()) return;

		if (frm.doc.docstatus === 1 && frm.doc.workflow_state === "Approved" && (frm.doc.pricing_type === "GMG" ? !frm.doc.sample_fg : (!frm.doc.sample_bom || !frm.doc.sample_fg))) {
			frm.add_custom_button(__("Complete Sample Manufacturing"), () => {
				frm.call({doc: frm.doc, method: "complete_sample_manufacturing", freeze: true,
					freeze_message: __("Completing sample Item and BOM…"),
					callback: () => frm.reload_doc()});
			}, __("Actions"));
		}
		for (const [field, doctype, label] of [["sample_fg", "Item", "Sample FG"], ["sample_bom", "BOM", "Sample BOM"],
			["sample_work_order", "Work Order", "Work Order"], ["material_request", "Material Request", "Material Request"], ["production_plan", "Production Plan", "Production Plan"]]) {
			if (frm.doc[field]) frm.add_custom_button(__(label), () => frappe.set_route("Form", doctype, frm.doc[field]), __("View"));
		}
		if (frm.doc.docstatus === 1 && frm.doc.workflow_state === "Approved" && frm.doc.sample_bom && frm.doc.sample_fg && frappe.model.can_create("Work Order")) {
			const add_work_order_button = () => {
			frm.add_custom_button(__("Create Work Order"), () => {
				const fields = [["fg_warehouse", "Finished Goods Warehouse", 1], ["source_warehouse", "Source Warehouse", 0], ["wip_warehouse", "Work In Progress Warehouse", 0]];
				frappe.prompt(fields.map(([fieldname, label, reqd]) => ({fieldname, label: __(label), reqd, fieldtype: "Link", options: "Warehouse",
					get_query: () => ({filters: {company: frm.doc.company, is_group: 0, disabled: 0}})})), values => {
					frm.call({doc: frm.doc, method: "create_work_order", args: values, freeze: true,
						freeze_message: __("Creating sample Work Order…"), callback: r => {
							if (r.message && r.message.work_order) {
								frm.reload_doc();
								frappe.set_route("Form", "Work Order", r.message.work_order);
							}
						}});
				}, __("Sample Work Order"), __("Create"));
			}, __("Create"));
			};
			frm.remove_custom_button(__("Create Work Order"), __("Create"));
			const npd_name = frm.doc.name;
			const linked_order = frm.doc.sample_work_order;
			if (!linked_order) {
				add_work_order_button();
			} else {
				frappe.db.get_value("Work Order", linked_order, "docstatus").then(r => {
					if (frm.doc.name !== npd_name || frm.doc.sample_work_order !== linked_order || frm.doc.docstatus !== 1 || frm.doc.workflow_state !== "Approved") return;
					if (r.message && [0, 2].includes(Number(r.message.docstatus))) add_work_order_button();
				});
			}
		}

		if (frm.doc.docstatus === 0 && frm.doc.pricing_type !== "GMG") frm.dashboard.set_headline(__("Enter total materials for the entire Sample Qty. Approval creates the sample FG and submitted BOM. Then use Create Work Order to manufacture the sample."));

		// ── Print / PDF (format by pricing type) ──
		frm.add_custom_button(__("Download PDF"), function () {
			const format = {
				Offset: "Offset NPD Sample Ticket",
				Flexo: "Flexo NPD Sample Ticket",
				GMG: "GMG NPD Sample Ticket",
			}[frm.doc.pricing_type] || "NPD Job Ticket";
			var url = "/api/method/frappe.utils.print_format.download_pdf?doctype=NPD+Request&name="
				+ encodeURIComponent(frm.doc.name)
				+ "&format=" + encodeURIComponent(format) + "&no_letterhead=1";
			window.open(frappe.urllib.get_full_url(url));
		}, __("Actions"));
	},
});

frappe.ui.form.on("NPD Required Material", {
	item_code(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const item = row.item_code;
		if (!item) {
			frappe.model.set_value(cdt, cdn, "uom", "");
			return;
		}
		frappe.db.get_value("Item", item, "stock_uom").then(r => {
			if (locals[cdt] && locals[cdt][cdn] && locals[cdt][cdn].item_code === item) {
				frappe.model.set_value(cdt, cdn, "uom", (r.message || {}).stock_uom || "");
			}
		});
	}
});


function add_gmg_actions(frm) {
	frm.set_query("gmg_material", () => ({filters:{item_group:["descendants of (inclusive)","Raw Material"],disabled:0,is_stock_item:1,has_variants:0}}));
	frm.dashboard.set_headline(__("GMG uses 24-inch material width. Enter total consumed length for all copies; metre-stocked material must be a 24-inch reel. Printing charges are recorded separately from stock valuation."));
	if (frm.is_new() || frm.doc.docstatus !== 1) return;
	if (frm.doc.gmg_stock_entry) frm.add_custom_button(__("GMG Repack"), () => frappe.set_route("Form","Stock Entry",frm.doc.gmg_stock_entry),__("View"));
	if (!frappe.user.has_role(["Pre-Print Team","System Manager"]) && frappe.session.user !== "Administrator") return;
	const run = (method,args) => frm.call({doc:frm.doc,method,args,freeze:true,callback:r=>{
		frm.reload_doc();if(r.message && r.message.stock_entry) frappe.set_route("Form","Stock Entry",r.message.stock_entry);
	}});
	if (["Pending Printing","Pending Stock Submission"].includes(frm.doc.gmg_status)) frm.add_custom_button(__("Create / Open GMG Repack"),()=>{
		if (frm.doc.gmg_stock_entry && frm.doc.gmg_status === "Pending Stock Submission") return frappe.set_route("Form","Stock Entry",frm.doc.gmg_stock_entry);
		frappe.prompt([
			{fieldname:"material",label:__("Raw Material (24-inch width)"),fieldtype:"Link",options:"Item",reqd:1,default:frm.doc.gmg_material,get_query:()=>({filters:{item_group:["descendants of (inclusive)","Raw Material"],disabled:0,is_stock_item:1,has_variants:0}})},
			{fieldname:"length",label:__("Actual Total Length (inches)"),fieldtype:"Float",reqd:1,default:frm.doc.gmg_length},
			...[['source_warehouse','Material Source Warehouse'],['target_warehouse','Sample FG Warehouse']].map(([fieldname,label])=>({fieldname,label:__(label),fieldtype:'Link',options:'Warehouse',reqd:1,get_query:()=>({filters:{company:frm.doc.company,disabled:0,is_group:0}})}))
		],v=>run('create_gmg_repack',v),__('GMG Material Consumption'),__('Create Draft Repack'));
	},__("GMG"));
	if (["Printed", "Ready for Handover"].includes(frm.doc.gmg_status)) frm.add_custom_button(__("Confirm GMG Handover"),()=>frappe.prompt([
		{fieldname:'recipient',label:__('Handed Over To'),fieldtype:'Data',reqd:1},
		{fieldname:'sheets',label:__('Sheets Handed Over'),fieldtype:'Int',reqd:1},
		{fieldname:'remarks',label:__('Remarks'),fieldtype:'Small Text'}
	],v=>run('confirm_gmg_handover',v),__('Internal Handover'),__('Confirm')),__('GMG'));
	if (frm.doc.gmg_stock_entry) frm.add_custom_button(__("Correct GMG Record"),()=>frappe.prompt(
		{fieldname:'reason',label:__('Correction reason'),fieldtype:'Small Text',reqd:1},v=>run('revise_gmg',v),__('GMG Correction')),__('GMG'));
}
