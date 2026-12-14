const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
let options, request, savedDraft;
const context = {Vue:{createApp(o){options=o;return {mount(){return {};}};}},
 frappe:{pages:{'offset-calculator':{}},call(r){request=r;},show_alert(){},msgprint(){throw Error('Unexpected validation');}},
 window:{localStorage:{getItem(){return savedDraft;}}},setTimeout,clearTimeout};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../../../nxtgen_savinda_pricing_calculator/page/offset_calculator/offset_calculator.js'),'utf8'),context);
context.oc_mount_app({});
const state=Object.assign(options.data(), {selectedSpecs:[],form:{ref:'CI',item_qty:100},additionalBreakdowns:[60,40],boardCountMode:'Breakdown',scheduleCalc(){},_draftKey(){return 'test';}});
Object.defineProperty(state,'calcPayload',{get(){return options.computed.calcPayload.call(state);}});
options.methods.saveCosting.call(state);
const payload=JSON.parse(request.args.payload);
assert.deepStrictEqual(payload.form.breakdown_qtys,[60,40]);
assert.equal(payload.form.board_count_mode,'Breakdown');
state.boardCountMode='Required';
assert.equal(state.calcPayload.form.breakdown_qtys.length,0);
savedDraft=JSON.stringify({form:{ref:'CI',item_qty:100},additionalBreakdowns:[60,40]});
assert.equal(options.methods.restoreDraft.call(state),true);
assert.equal(state.boardCountMode,'Breakdown');
savedDraft=JSON.stringify({form:{ref:'CI',item_qty:100},additionalBreakdowns:[60,40],boardCountMode:'Required'});
options.methods.restoreDraft.call(state);
assert.equal(state.boardCountMode,'Required');
console.log('Breakdown save payload, mode selection, and legacy/new draft restoration passed.');

let errors = [], pending;
context.frappe.msgprint = message => errors.push(message);
state.additionalBreakdowns = [];
state.newBreakdownQty = '40';
state.ensureManualBreakdown = done => done();
options.methods.addBreakdown.call(state);
options.methods.addBreakdown.call(state);
assert.deepStrictEqual(state.additionalBreakdowns, [40, 40]);
assert.equal(state.newBreakdownQty, '40');
options.methods.addBreakdown.call(state);
assert.equal(errors.length, 1);
assert.deepStrictEqual(state.additionalBreakdowns, [40, 40]);
assert.equal(state.newBreakdownQty, '40');
state.newBreakdownQty = '20';
state.ensureManualBreakdown = done => { pending = done; };
options.methods.addBreakdown.call(state);
state.additionalBreakdowns.push(20);
pending();
assert.deepStrictEqual(state.additionalBreakdowns, [40, 40, 20]);
assert.equal(errors.length, 2);
options.methods.removeBreakdown.call(state, 2);
state.ensureManualBreakdown = done => done();
options.methods.addBreakdown.call(state);
assert.deepStrictEqual(state.additionalBreakdowns, [40, 40, 20]);
assert.equal(state.newBreakdownQty, '20');
console.log('Repeated split entry, quantity limit, exact remaining quantity, and asynchronous validation passed.');

state.loadMaterialGuidance = state.loadSwitcher = () => {};
state.effectiveSkip = () => false;
for (const unit of ['Per Cut Sheet', 'Per Full Sheet']) {
    const assignment = {manual_process: true, manual_unit: unit, manual_unit_cost: 2.5};
    state.selectedSpecs = [{spec_name: 'Varnish', has_machine: 1, cost_facts: [], machine_assignment: assignment}];
    options.methods.loadExisting.call(state, 'CB-1');
    request.callback({message: {selected_specs: state.selectedSpecs, sheet_overrides: {wastage: 101}}});
    const restored = state.calcPayload;
    const manual = restored.selected_specs[0].machine_assignment;
    assert.strictEqual(manual.manual_process, true);
    assert.strictEqual(manual.manual_unit, unit);
    assert.strictEqual(manual.manual_unit_cost, 2.5);
    assert.strictEqual(restored.sheet_overrides.wastage, 101);
}
console.log('Manual sheet units, rate and wastage override survive reopening.');
