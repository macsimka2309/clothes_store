import {test} from 'node:test';
import assert from 'node:assert/strict';
import {metric, percentile, range, acceptance, flatten} from '../app/types.ts';
const r=(tee,hoodie,rating,intent)=>({id:'a',tee,hoodie,rating,intent,product:'tee',comment:'',gender:'male',date:'',submission:'a'});
const rows=[r(0,0,1,1),r(1000,3000,3,3),r(2000,4000,4,4),r(3000,6000,5,5)];
test('metrics: mean, purchase intent, positive median',()=>{assert.deepEqual(metric(rows),{n:4,avg:3.25,buy:50,tee:2000,hoodie:4000})});
test('price ranges exclude zero but acceptance includes zero',()=>{assert.deepEqual(range(rows,'tee'),{count:3,low:1500,high:2500,median:2000});assert.equal(acceptance(rows,'tee',2000),50);assert.equal(acceptance(rows,'hoodie',6000),25)});
test('empty samples have no estimates',()=>{assert.equal(metric([]).avg,null);assert.equal(percentile([],0.5),null);assert.equal(acceptance([],'tee',1000),null);assert.equal(range([],'tee').count,0)});
test('flatten preserves gender and submission id',()=>{const f=flatten([{id:'b',gender:'female',created:'date',answers:[rows[0]]}]);assert.equal(f[0].gender,'female');assert.equal(f[0].submission,'b')});
