const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const handlers = {};
let options, serial = 0;
const ctx = {
	frappe: {
		ui: { form: { on(dt, events) { Object.assign(handlers[dt] ||= {}, events); } } },
		utils: {get_random: () => "key" + ++serial, escape_html: s => s},
		pages: {"bom-builder": {}},
	},
	Vue: {createApp(definition) { options = definition; return {mount() {}}; }},
};
ctx.window = ctx;
vm.createContext(ctx);
for (const file of ["doctype/savinda_quotation/savinda_quotation.js", "page/bom_builder/bom_builder.js"]) {
	vm.runInContext(fs.readFileSync(path.resolve(__dirname, "../../../nxtgen_savinda_pricing_calculator", file), "utf8"), ctx);
}

let choices;
const gangForm = {doc: {is_gang_printing: 1}, _gang_fg_names: {A: "Front", B: "Back", C: "Front"}};
const productKey = name => ctx._fg_product_key({name, item_name: "Front"}, gangForm);
assert.notEqual(productKey("A"), productKey("B"));
assert.equal(productKey("A"), productKey("C"));
const items = [
	{item_name: "Together", qty: 60000, cost_item: "CI", unit_cost: 4.1221, base_selling_price: 4.76},
	{item_name: "Front", qty: 30000, finish_good: "A", unit_cost: 6.0085, base_selling_price: 7.14},
	{item_name: "Back", qty: 30000, finish_good: "B", unit_cost: 3.1764, base_selling_price: 2.36},
];
const frm = {
	doc: {items, is_gang_printing: 1, cost_sheet: "CS"},
	_margin_cost_sheet: "CS", _margin_pricing_type: "Flexo",
	fields_dict: {items: {grid: {update_docfield_property(field, key, value) { choices = value; }}}},
	set_value(field, value) { this.doc[field] = value; }, refresh_field() {},
};
ctx.frappe.get_doc = (dt, index) => items[index];
const header = handlers["Savinda Quotation"], child = handlers["Savinda Quotation Item"];
header.is_gang_printing(frm);
items[0].item_purpose = "BOM Base Item";
child.item_purpose(frm, "", 0);
assert.equal(items[0].gang_id, "G01");
assert.match(choices[1].label, /Together.*CI/);
items[1].linked_base_item = items[2].linked_base_item = choices[1].value;
child.linked_base_item(frm);
assert.equal(frm.doc.profit_margin, 13.401260504);
assert.equal(items[2].base_qty, 60000);
assert.equal(ctx._all_quotation_rows_have_fg(frm), true);
items[0].gang_id = "New ID";
items.reverse();
child.gang_id(frm);
assert.equal(items[0].gang_id, "New ID");
items.pop();
child.items_remove(frm);
assert.equal(items[0].linked_base_item, "");
assert.equal(frm.doc.profit_margin, 0);
frm.doc.is_gang_printing = 0;
header.is_gang_printing(frm);
assert.equal(frm.doc.profit_margin, -34.593220339);

ctx.bb_mount_app({});
const builder = Object.assign({}, options.data(), options.methods);
for (const [field, get] of Object.entries(options.computed)) Object.defineProperty(builder, field, {get});
builder.quotationGang = builder.gang = true;
builder.gangSources = [
	{key: "one", id: "G01", cb: "cb", quantities: {A: 30000, B: 30000}},
	{key: "two", id: "G02", cb: "cb", quantities: {A: 50000, B: 50000}},
];
let calls = [];
builder.loadBomData = () => calls.push([builder.gangId, builder.calcBreakdown, builder.mfgQty]);
for (const key of ["two", "one"]) {
	builder.gangKey = key;
	builder.selectQuotedRun();
}
assert.deepEqual(calls, [["G02", "cb", 100000], ["G01", "cb", 60000]]);
builder.gangSources[1].problem = "Missing FG";
builder.gangKey = "two";
builder.selectQuotedRun();
assert.equal(builder.error, "Missing FG");
assert.equal(builder.calcBreakdown, "");
assert.equal(calls.length, 2);
