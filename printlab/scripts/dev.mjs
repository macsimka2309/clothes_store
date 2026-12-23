import { spawn } from 'node:child_process';
const args=process.argv.slice(2);let host='127.0.0.1',port='3080';
for(let i=0;i<args.length;i++){if(args[i]==='--host'||args[i]==='-H')host=args[++i];else if(args[i]==='--port'||args[i]==='-p')port=args[++i];else if(args[i]!=='--strictPort')throw Error('Unsupported dev argument: '+args[i]);}
if(!['127.0.0.1','localhost'].includes(host)||!/^\d{1,5}$/.test(port)||Number(port)>65535||Number(port)<1)throw Error('Development server must use loopback and valid port');
const child=spawn(process.execPath,['node_modules/next/dist/bin/next','dev','--webpack','-H',host,'-p',port],{stdio:'inherit',env:process.env});for(const signal of ['SIGINT','SIGTERM'])process.on(signal,()=>child.kill(signal));child.on('exit',code=>process.exit(code??0));
