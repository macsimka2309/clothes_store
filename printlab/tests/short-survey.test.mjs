import {test} from 'node:test';
import assert from 'node:assert/strict';
import {bandFor,parseShortAnswer,readStoredShortAnswer,lastPurchaseOptions,isLastPurchasePrice,lastPurchaseLabel} from '../app/short-survey.ts';
const base={version:5,age:'25-34',city:'moscow',selected:['a'],none:false,price:{kind:'band',band:'3500-4999'},comment:'  test  '};
test('v5 accepts all seven actual purchase categories; independent from willingness to pay',()=>{
 assert.equal(lastPurchaseOptions.length,7);
 for(const [lastPurchasePrice,label] of lastPurchaseOptions){
  assert.ok(isLastPurchasePrice(lastPurchasePrice));
  assert.equal(lastPurchaseLabel(lastPurchasePrice),label);
  assert.deepEqual(parseShortAnswer({...base,lastPurchasePrice},['a']),{version:5,age:base.age,city:base.city,shown:['a'],selected:['a'],price:base.price,lastPurchasePrice,comment:'test'});
 }
 for(const lastPurchasePrice of [undefined,null,'none','bogus',3500,[],['unknown','never']])assert.equal(parseShortAnswer({...base,lastPurchasePrice},['a']),null);
});
test('price band boundaries',()=>{
 for(const [n,id] of [[3499,'under3500'],[3500,'3500-4999'],[4999,'3500-4999'],[5000,'5000-6499'],[6499,'5000-6499'],[6500,'6500-8000'],[8000,'6500-8000'],[8001,'over8000']])assert.equal(bandFor(n),id);
});
test('zero selection keeps actual purchase; v4 read-only and has no fabricated value',()=>{
 const zero=parseShortAnswer({...base,lastPurchasePrice:'never',selected:[],none:true,price:null},['a']);assert.equal(zero.lastPurchasePrice,'never');assert.equal(zero.price,null);
 const v4={version:4,age:base.age,city:base.city,shown:['a'],selected:['a'],price:base.price,comment:''};assert.deepEqual(readStoredShortAnswer(v4),v4);assert.equal(lastPurchaseLabel(undefined),'Вопрос не задавался');assert.equal(parseShortAnswer({...base,version:4},['a']),null);assert.equal(readStoredShortAnswer({...v4,version:5}),null);
});
