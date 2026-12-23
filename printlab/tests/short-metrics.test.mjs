import {test} from 'node:test';
import assert from 'node:assert/strict';
import {shortMetrics,shortCsvRows} from '../app/short-metrics.ts';
const base={age:'25-34',city:'moscow',shown:['a','b'],selected:['a'],price:{kind:'band',band:'3500-4999'},comment:''};
const rows=[{id:'one',gender:'male',created:'',answers:[],short:{...base,version:5,lastPurchasePrice:'3500-4999'}},{id:'two',gender:'female',created:'',answers:[],short:{...base,version:5,lastPurchasePrice:'unknown',selected:[],price:null}},{id:'three',gender:'male',created:'',answers:[],short:{...base,version:4}},{id:'four',gender:'other',created:'',answers:[],short:{...base,version:5,lastPurchasePrice:'never'}},{id:'legacy',gender:'male',created:'',answers:[]}];
test('actual price denominators exclude histories and retain unknown/never; WTP and shown unchanged',()=>{
 const m=shortMetrics(rows);assert.deepEqual(m.byPrint.get('a'),{shown:4,chosen:3});assert.deepEqual(m.byPrint.get('b'),{shown:4,chosen:0});assert.equal(m.prices.get('all').get('3500-4999'),3);assert.equal(m.prices.get('all').get('skipped'),1);
 assert.equal(m.purchaseTotals.get('all'),3);assert.equal(m.purchaseTotals.get('male'),1);assert.equal(m.purchases.get('female').get('unknown'),1);assert.equal(m.purchases.get('other').get('never'),1);assert.equal(m.purchaseTotals.get('skip')??0,0);
});
test('export separates willingness to pay and actual price, includes v4 history with empty actual value',()=>{
 const csv=shortCsvRows({submissions:rows});const last=csv[0].indexOf('Стоимость последней футболки');const wtp=csv[0].indexOf('Ценовой диапазон');assert.equal(csv[1][last],'3 500–4 999 ₽');assert.equal(csv[2][last],'Не помню');assert.equal(csv[2][wtp],'');assert.equal(csv[3][last],'');assert.equal(csv[3][wtp],'3 500–4 999 ₽');assert.equal(csv[4][last],'Не покупал(а)');assert.equal(csv.length,5);
});
