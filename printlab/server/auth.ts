import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
const COOKIE='printlab_session';
const EXPIRE_SECONDS=8*3600;
export const origin=()=>process.env.PRINTLAB_ORIGIN||'http://127.0.0.1:3080';
// The password-free mode is deliberately restricted to the configured loopback port.
export function localModeEnabled(){
 if(process.env.PRINTLAB_LOCAL_NO_AUTH!=='1')return false;
 try{const u=new URL(origin());return u.protocol==='http:'&&['127.0.0.1','localhost'].includes(u.hostname)&&Boolean(u.port)&&u.pathname==='/'&&!u.username&&!u.password&&!u.search&&!u.hash}catch{return false}
}
export function isLocalAdmin(r:Request){
 if(!localModeEnabled())return false;
 const port=new URL(origin()).port,host=r.headers.get('host');
 return (host===`127.0.0.1:${port}`||host===`localhost:${port}`)&&r.headers.get('sec-fetch-site')!=='cross-site';
}
export const isSameOrigin=(r:Request)=>isLocalAdmin(r)?r.headers.get('origin')===`http://${r.headers.get('host')}`:r.headers.get('origin')===origin();
const configured=()=>Boolean((process.env.PRINTLAB_ADMIN_PASSWORD||'').length>=12 && (process.env.PRINTLAB_SESSION_SECRET||'').length>=32);
const digest=(v:string)=>createHash('sha256').update(v).digest();
const secureEqual=(a:string,b:string)=>timingSafeEqual(digest(a),digest(b));
function mac(value:string){return createHmac('sha256',process.env.PRINTLAB_SESSION_SECRET||'').update(value).digest('base64url');}
const opts=()=>`Path=/; HttpOnly; SameSite=Strict; ${origin().startsWith('https://')?'Secure; ':''}`;
export function checkPassword(p:unknown){return configured()&&typeof p==='string'&&p.length<=500&&secureEqual(p,process.env.PRINTLAB_ADMIN_PASSWORD!);}
export function hasAuthConfig(){return configured();}
export function sessionCookie(){const expiry=Math.floor(Date.now()/1000)+EXPIRE_SECONDS;const body=`${expiry}.${randomBytes(24).toString('base64url')}`;return `${COOKIE}=${body}.${mac(body)}; ${opts()}Max-Age=${EXPIRE_SECONDS}`;}
export function clearCookie(){return `${COOKIE}=; ${opts()}Max-Age=0`;}
export function isAdmin(r:Request){
 if(isLocalAdmin(r))return true;
 if(!configured())return false;
 const value=r.headers.get('cookie')?.split(';').map(s=>s.trim()).find(s=>s.startsWith(COOKIE+'='))?.slice(COOKIE.length+1);
 if(!value||value.length>200)return false;
 const [exp,nonce,sig,...extra]=value.split('.'); if(extra.length||!exp||!nonce||!sig||!/^\d+$/.test(exp)||Number(exp)<=Date.now()/1000)return false;
 return secureEqual(sig,mac(`${exp}.${nonce}`));
}
let failures:number[]=[];
export function authLimited(){failures=failures.filter(x=>Date.now()-x<60_000);return failures.length>=8;}
export function authFailure(){failures.push(Date.now());}
export function resetFailures(){failures=[];}
