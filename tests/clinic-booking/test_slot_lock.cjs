const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const os=require('node:os');
const path=require('node:path');

(async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'slot-lock-'));
 process.env.LOCK_DIR=dir;
 const {reserve}=require('../../services/slot-lock/server.cjs');
 const now=new Date('2030-01-01T00:00:00Z');
 process.env.RESERVATION_TTL_SECONDS='60';
 const base={doctor_id:'doctor-test',start_at:'2030-01-02T09:30:00+03:00',end_at:'2030-01-02T10:15:00+03:00'};
 const results=await Promise.all(Array.from({length:20},(_,i)=>reserve({...base,appointment_id:'appointment-'+i},now)));
 assert.equal(results.filter(x=>x.reserved).length,1,'يجب أن يفوز حجز واحد فقط');
 const winner=results.find(x=>x.reserved);
 const repeat=await reserve({...base,appointment_id:winner.appointment_id},now);
 assert.equal(repeat.reserved,true);assert.equal(repeat.idempotent,true);
 const afterExpiry=new Date(now.getTime()+61000);
 const expiredRace=await Promise.all([
  reserve({...base,appointment_id:winner.appointment_id},afterExpiry),
  reserve({...base,appointment_id:'after-expiry-competitor'},afterExpiry),
 ]);
 assert.equal(expiredRace.filter(x=>x.reserved).length,1,'بعد انتهاء القفل يجب أن يفوز طلب واحد فقط');
 const overlap=await Promise.all([
  reserve({doctor_id:'overlap-doctor',appointment_id:'overlap-a',start_at:'2030-01-02T09:00:00+03:00',end_at:'2030-01-02T09:30:00+03:00'},now),
  reserve({doctor_id:'overlap-doctor',appointment_id:'overlap-b',start_at:'2030-01-02T09:15:00+03:00',end_at:'2030-01-02T09:45:00+03:00'},now),
 ]);
 assert.equal(overlap.filter(x=>x.reserved).length,1,'يجب منع الفترات المتداخلة ذات بدايات مختلفة');
 const past=await reserve({doctor_id:'doctor-test',appointment_id:'past-test',start_at:'2029-12-31T23:00:00Z',end_at:'2029-12-31T23:30:00Z'},now);
 assert.equal(past.reserved,false);assert.equal(past.reason,'past_slot');
 const invalid=await reserve({doctor_id:'bad doctor',appointment_id:'x',start_at:'2030-01-02T00:00:00Z',end_at:'2030-01-02T00:30:00Z'},now);
 assert.equal(invalid.reserved,false);assert.equal(invalid.reason,'invalid_request');
 await fs.rm(dir,{recursive:true,force:true});
 console.log(JSON.stringify({tests:6,passed:6}));
})().catch(error=>{console.error(error);process.exit(1)});
