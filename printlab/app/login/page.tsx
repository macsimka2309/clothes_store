import { redirect } from 'next/navigation';
import { headers } from 'next/headers';
import { isLocalAdmin } from '../../server/auth';
import Login from './login-client';
export const dynamic='force-dynamic';
export default async function Page(){const h=await headers();if(isLocalAdmin(new Request('http://127.0.0.1/',{headers:h})))redirect('/');return <Login/>}
