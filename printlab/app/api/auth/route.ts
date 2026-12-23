import { authLimited, authFailure, checkPassword, clearCookie, hasAuthConfig, isSameOrigin, resetFailures, sessionCookie } from '../../../server/auth';
export const runtime='nodejs';
export const dynamic='force-dynamic';
export async function POST(r:Request){
 const json=(data:object,status=200,extra:Record<string,string>={})=>Response.json(data,{status,headers:{'Cache-Control':'no-store',...extra}});
 if(!isSameOrigin(r))return json({error:'Недопустимый источник запроса'},403);
 if(new URL(r.url).searchParams.get('action')==='logout')return json({ok:true},200,{'Set-Cookie':clearCookie()});
 if(!hasAuthConfig())return json({error:'Вход не настроен. Проверьте конфигурацию сервера.'},503);
 if(authLimited())return json({error:'Слишком много попыток. Повторите через минуту.'},429,{'Retry-After':'60'});
 if(Number(r.headers.get('content-length')||0)>4096)return json({error:'Слишком длинный запрос'},413);
 try{const b=await r.json();if(!checkPassword(b?.password)){authFailure();return json({error:'Неверный пароль'},401)}resetFailures();return json({ok:true},200,{'Set-Cookie':sessionCookie()});}catch{return json({error:'Некорректный запрос'},400)}
}
