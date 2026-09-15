const http=require('node:http');
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');

const SAFE=/^[A-Za-z0-9._-]{1,120}$/;
const lockDir=()=>process.env.LOCK_DIR||'/data/locks';
const ttlMs=()=>Math.max(60,Number(process.env.RESERVATION_TTL_SECONDS)||300)*1000;
const hash=value=>crypto.createHash('sha256').update(value).digest('hex');
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));

async function withDoctorLock(doctorId,callback){
 const root=lockDir();await fs.mkdir(root,{recursive:true});
 const lock=path.join(root,'.doctor-'+hash(doctorId)+'.lock');
 let acquired=false;
 for(let attempt=0;attempt<200;attempt++){
  try{await fs.mkdir(lock,{mode:0o700});acquired=true;break;}
  catch(error){
   if(error.code!=='EEXIST')throw error;
   try{const stat=await fs.stat(lock);if(Date.now()-stat.mtimeMs>30000)await fs.rm(lock,{recursive:true,force:true});}
   catch(statError){if(statError.code!=='ENOENT')throw statError;}
   if(!acquired)await wait(10);
  }
 }
 if(!acquired)return {reserved:false,reason:'lock_busy'};
 try{return await callback(root);}finally{await fs.rm(lock,{recursive:true,force:true});}
}

async function reserve(input,now=new Date()){
 if(!input||!SAFE.test(String(input.doctor_id||''))||!SAFE.test(String(input.appointment_id||'')))return {reserved:false,reason:'invalid_request'};
 const start=new Date(input.start_at),end=new Date(input.end_at);
 if(!Number.isFinite(start.getTime())||!Number.isFinite(end.getTime())||end<=start)return {reserved:false,reason:'invalid_request'};
 if(start<=now)return {reserved:false,reason:'past_slot'};
 const doctorId=String(input.doctor_id),appointmentId=String(input.appointment_id);
 return withDoctorLock(doctorId,async root=>{
  const active=[];
  for(const entry of await fs.readdir(root,{withFileTypes:true})){
   if(!entry.isFile()||!entry.name.endsWith('.json'))continue;
   const file=path.join(root,entry.name);let current;
   try{current=JSON.parse(await fs.readFile(file,'utf8'));}catch{continue;}
   if(current.doctor_id!==doctorId)continue;
   const expires=new Date(current.expires_at);
   if(!Number.isFinite(expires.getTime())||expires<=now){await fs.rm(file,{force:true});continue;}
   active.push(current);
  }
  const same=active.find(current=>current.appointment_id===appointmentId);
  if(same){
   const exact=new Date(same.start_at).getTime()===start.getTime()&&new Date(same.end_at).getTime()===end.getTime();
   return exact?{reserved:true,idempotent:true,appointment_id:appointmentId}:{reserved:false,reason:'appointment_conflict'};
  }
  const overlaps=active.some(current=>start<new Date(current.end_at)&&end>new Date(current.start_at));
  if(overlaps)return {reserved:false,reason:'slot_taken'};
  const record={appointment_id:appointmentId,doctor_id:doctorId,start_at:start.toISOString(),end_at:end.toISOString(),expires_at:new Date(now.getTime()+ttlMs()).toISOString()};
  const file=path.join(root,hash(`${doctorId}\0${start.toISOString()}\0${end.toISOString()}`)+'.json');
  try{const handle=await fs.open(file,'wx',0o600);try{await handle.writeFile(JSON.stringify(record));}finally{await handle.close();}}
  catch(error){if(error.code==='EEXIST')return {reserved:false,reason:'slot_taken'};throw error;}
  return {reserved:true,idempotent:false,appointment_id:appointmentId};
 });
}

function send(response,status,body){const data=JSON.stringify(body);response.writeHead(status,{'content-type':'application/json; charset=utf-8','content-length':Buffer.byteLength(data)});response.end(data);}
function start(){
 const server=http.createServer((request,response)=>{
  if(request.method==='GET'&&request.url==='/health')return send(response,200,{ok:true});
  if(request.method!=='POST'||request.url!=='/reserve')return send(response,404,{error:'not_found'});
  let raw='';request.setEncoding('utf8');
  request.on('data',chunk=>{raw+=chunk;if(raw.length>16384)request.destroy();});
  request.on('end',async()=>{try{send(response,200,await reserve(JSON.parse(raw||'{}')));}catch{send(response,400,{reserved:false,reason:'invalid_request'});}});
 });
 server.listen(Number(process.env.PORT)||3000,'0.0.0.0');return server;
}
if(require.main===module)start();
module.exports={reserve,start};
