import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { randomBytes, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { request as httpRequest } from 'node:http';
import { DatabaseSync } from 'node:sqlite';
const port=Number(process.env.PRINTLAB_TEST_PORT||3092), origin=`http://127.0.0.1:${port}`;
const dir=await mkdtemp(join(tmpdir(),'printlab-test-'));
const password='test-'+randomBytes(18).toString('hex'), secret=randomBytes(32).toString('hex');
let server;
const request=async (path,options={})=>fetch(origin+path,options);
async function start(localMode=false){
 server=spawn(process.execPath,['node_modules/next/dist/bin/next','start','-H','127.0.0.1','-p',String(port)],{stdio:['ignore','pipe','pipe'],env:{...process.env,NEXT_TELEMETRY_DISABLED:'1',PRINTLAB_DATA_DIR:dir,PRINTLAB_ORIGIN:origin,PRINTLAB_ADMIN_PASSWORD:password,PRINTLAB_SESSION_SECRET:secret,PRINTLAB_LOCAL_NO_AUTH:localMode?'1':'0'}});
 server.stdout.on('data',d=>process.stdout.write(d));server.stderr.on('data',d=>process.stderr.write(d));
 for(let i=0;i<80;i++){if(server.exitCode!==null)throw Error('server exited');try{const r=await request('/login');if(r.ok)return;}catch{}await new Promise(r=>setTimeout(r,150));}throw Error('server did not start');
}
async function stop(){if(server&&server.exitCode===null){server.kill('SIGTERM');await once(server,'exit')}}
const api=(action,id='')=>`/api/research?action=${action}${id?'&id='+id:''}`;
function post(path,body,cookie='',requestOrigin=origin){const form=body instanceof FormData;return request(path,{method:'POST',headers:{Origin:requestOrigin,...(cookie?{Cookie:cookie}:{}),...(form?{}:{'Content-Type':'application/json'})},body:form?body:JSON.stringify(body)});}
async function status(r,n){assert.equal(r.status,n,await r.clone().text());return r;}
let cookie;async function auth(){const r=await status(await post('/api/auth',{password}),200);cookie=r.headers.get('set-cookie').split(';')[0];assert.match(r.headers.get('set-cookie'),/HttpOnly/i);assert.match(r.headers.get('set-cookie'),/SameSite=Strict/i);}
try{
 await start();
 await status(await request('/'),200);await status(await request('/survey'),200);
 await status(await request(api('workspace'),{headers:{'oai-authenticated-user-id':'spoof'}}),401);
 await status(await post('/api/auth',{password:'invalid'}),401);await status(await post('/api/auth',{password},'','https://invalid.example'),403);await auth();
 let ws=await (await status(await request(api('workspace'),{headers:{Cookie:cookie}}),200)).json();assert.equal(ws.study.status,false);assert.equal(ws.prints.length,0);assert.equal(ws.submissions.length,0);
 const id=ws.study.id;await status(await request(api('survey',id)),403);await status(await request(api('survey',id)+'&preview=1'),403);await status(await request(api('survey',id)+'&preview=1',{headers:{Cookie:cookie}}),200);
 const config={title:'ПринтЛаб — тест',description:'Исследование',teePrices:[3490,4490],hoodiePrices:[5490,6490],status:true};await status(await post(api('settings'),config,cookie),400);
 const img=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a/pIAAAAASUVORK5CYII=','base64');
 let form=new FormData();form.append('title','Тестовый принт');form.append('description','Только автоматическая проверка');form.append('image',new Blob([img],{type:'image/png'}),'example.png');
 const created=await (await status(await post(api('add'),form,cookie),200)).json();const pid=created.id;
 await status(await request(api('image',pid)),404);const privateImage=await status(await request(api('image',pid),{headers:{Cookie:cookie}}),200);assert.deepEqual(Buffer.from(await privateImage.arrayBuffer()),img);
 await status(await post(api('settings'),config,cookie),200);const survey=await (await status(await request(api('survey',id)),200)).json();assert.equal(survey.questionnaireVersion,5);assert.equal(survey.preview,false);await status(await request(api('image',pid)),200);
 const addPrint=async n=>{
  const data=new FormData();
  data.append('title','Принт '+n);
  data.append('image',new Blob([img],{type:'image/png'}),'example.png');
  return (await (await status(await post(api('add'),data,cookie),200)).json()).id;
 };
 const ids=[pid];
 for(let i=1;i<11;i++)ids.push(await addPrint(i));
 const selection=async (attempt=randomUUID(),preview=false,session='')=>
  (await (await status(await post(api('selection'),{study:id,id:attempt,preview},session),200)).json()).prints.map(p=>p.id);
 await status(await post(api('settings'),{...config,printLimit:8}),401);
 for(const printLimit of [0,-1,1.5,'8'])await status(await post(api('settings'),{...config,printLimit},cookie),400);
 assert.equal((await selection()).length,11);
 await status(await post(api('settings'),{...config,printLimit:8},cookie),200);
 const attempt=randomUUID();
 const shown=await selection(attempt);
 assert.equal(shown.length,8);
 assert.equal(new Set(shown).size,8);
 assert.deepEqual(await Promise.all([selection(attempt),selection(attempt)]),[shown,shown]);
 const second=await selection();
 assert.ok(ids.filter(p=>!shown.includes(p)).every(p=>second.includes(p)));
 const db=new DatabaseSync(join(dir,'printlab.sqlite3'),{readOnly:true});
 const count=()=>db.prepare('SELECT count(*) AS total FROM survey_impressions').get().total;
 const previewCount=count();
 assert.equal((await selection(randomUUID(),true,cookie)).length,8);
 assert.equal(count(),previewCount);
 db.close();
 await status(await post(api('selection'),{study:id,id:randomUUID(),preview:true}),403);

 const baseAnswer={version:5,lastPurchasePrice:"3500-4999",age:'under18',city:'otherRu',selected:[shown[0]],none:false,price:{kind:'custom',amount:6500},comment:''};
 const submission={id:attempt,study:id,gender:'female',answer:baseAnswer};
 for(const changes of [
  {lastPurchasePrice:undefined},{lastPurchasePrice:'invalid'},{lastPurchasePrice:['unknown','never']},{version:4},{age:'no'}, {city:'outsideRu'}, {selected:[ids.find(p=>!shown.includes(p))]}, {selected:shown.slice(0,6)},
  {selected:[shown[0],shown[0]]}, {none:true}, {price:null}, {price:{kind:'custom',amount:0}},
  {price:{kind:'custom',amount:1.5}}, {price:{kind:'band',band:'x'}}, {price:{kind:'none',amount:3000}},
 ])await status(await post(api('submit'),{...submission,answer:{...baseAnswer,...changes}}),400);
 await status(await post(api('submit'),submission,'','https://invalid.example'),403);

 await status(await post(api('archive'),{id:shown[0],active:false},cookie),200);
 assert.ok(!(await selection()).includes(shown[0]));
 await status(await request(api('image',shown[0])),404);
 await status(await request(api('image',shown[0])+'&attempt='+randomUUID()),404);
 await status(await request(api('image',shown[0])+'&attempt='+attempt),200);
 await status(await request(api('image',shown[0])+'&attempt='+attempt+'&thumbnail=1'),200);
 const edited=new FormData();
 edited.append('id',shown[0]);edited.append('title','Изменённый принт');
 const retired=await (await status(await post(api('edit'),edited,cookie),200)).json();
 await status(await post(api('delete'),{id:retired.id},cookie),200);
 assert.equal(retired.preserved,true);
 assert.deepEqual(await selection(attempt),shown);

 await status(await post(api('submit'),submission),200);
 const dup=await (await status(await post(api('submit'),submission),200)).json();
 assert.equal(dup.duplicate,true);
 for(const price of [null,{kind:'none'},{kind:'band',band:'3500-4999'}]){
  const otherAttempt=randomUUID(),prints=await selection(otherAttempt);
  await status(await post(api('submit'),{...submission,id:otherAttempt,answer:{
   ...baseAnswer,lastPurchasePrice:price?'unknown':'never',age:'45plus',selected:price?[prints[0]]:[],none:!price,price,
  }}),200);
 }
 ws=await (await status(await request(api('workspace'),{headers:{Cookie:cookie}}),200)).json();
 assert.equal(ws.submissions.length,4);
 assert.deepEqual(ws.submissions.find(s=>s.id===attempt).short.shown,shown);
 assert.equal(ws.submissions.find(s=>s.id===attempt).short.price.amount,6500);
 assert.equal(ws.submissions.find(s=>s.id===attempt).short.lastPurchasePrice,'3500-4999');
 assert.ok(ws.submissions.some(s=>s.short.lastPurchasePrice==='never' && s.short.price===null));
 // Historical fixtures are added directly as stored versions, never via the v5 endpoint.
 const historical=new DatabaseSync(join(dir,'printlab.sqlite3'));
 const insert=historical.prepare('INSERT INTO submissions(id,study,gender,payload,created) VALUES(?,?,?,?,?)');
 const priorId=randomUUID(),olderId=randomUUID(),oldestId=randomUUID();
 const historicalV4={version:4,age:'25-34',city:'moscow',shown,selected:[shown[0]],price:{kind:'none'},comment:''};
 const legacy=[{id:shown[0],rating:4,intent:4,product:'tee',tee:3500,hoodie:0,comment:''}];
 insert.run(priorId,id,'male',JSON.stringify(historicalV4),new Date().toISOString());
 insert.run(olderId,id,'male',JSON.stringify({answers:legacy,questionnaire:{version:3,profile:{},preferences:{}}}),new Date().toISOString());
 insert.run(oldestId,id,'male',JSON.stringify(legacy),new Date().toISOString());
 historical.close();
 ws=await (await status(await request(api('workspace'),{headers:{Cookie:cookie}}),200)).json();
 assert.deepEqual(ws.submissions.find(s=>s.id===priorId).short,historicalV4);
 assert.equal(ws.submissions.find(s=>s.id===olderId).questionnaire.version,3);
 assert.deepEqual(ws.submissions.find(s=>s.id===oldestId).answers,legacy);
 for(const print of ws.prints.filter(p=>p.active).slice(3))
  await status(await post(api('archive'),{id:print.id,active:false},cookie),200);
 assert.equal((await selection()).length,3);
 await status(await post(api('settings'),{...config,status:false},cookie),200);
 await status(await post(api('submit'),{...submission,id:randomUUID()}),403);
 await status(await request(api('image',shown[0])+'&attempt='+attempt),404);
 await stop();await start();
 ws=await (await status(await request(api('workspace'),{headers:{Cookie:cookie}}),200)).json();
 assert.equal(ws.submissions.length,7);
 assert.equal(ws.prints.find(p=>p.id===shown[0]).retired,1);
 assert.equal(ws.study.status,false);
 assert.equal(ws.study.printLimit,8);
 for(const print of ws.prints.filter(p=>p.active))
  await status(await post(api('archive'),{id:print.id,active:false},cookie),200);
 await status(await post(api('selection'),{study:id,id:randomUUID(),preview:true},cookie),409);
 const logout=await status(await post('/api/auth?action=logout',{},cookie),200);assert.match(logout.headers.get('set-cookie'),/Max-Age=0/);
 await status(await request(api('workspace')),401);
 await stop();await start(true);
 const local=await (await status(await request(api('workspace')),200)).json();assert.equal(local.localMode,true);assert.equal(local.submissions.length,7);
 await status(await request(api('workspace'),{headers:{'Sec-Fetch-Site':'cross-site'}}),401);
 const invalidHostStatus=await new Promise((resolve,reject)=>{const req=httpRequest({hostname:'127.0.0.1',port,path:api('workspace'),headers:{Host:'example.invalid'}},res=>{res.resume();resolve(res.statusCode)});req.on('error',reject);req.end()});assert.equal(invalidHostStatus,401);
 await status(await post(api('settings'),{...config,status:false},'','https://invalid.example'),403);
 await status(await post(api('settings'),{...config,status:false}),200);
 const oldLogin=await request('/login',{redirect:'manual'});assert.equal(oldLogin.status,307);assert.equal(oldLogin.headers.get('location'),'/');
 console.log('Password-free loopback mode passed: direct workspace access, cross-site guards, local save, login redirect.');
 console.log('Integration passed: auth & spoofing, origin, closed/preview, upload, publish, public image, invalid & duplicate submission, owner results, close, archive, persistence, logout.');
}finally{await stop();await rm(dir,{recursive:true,force:true});}
