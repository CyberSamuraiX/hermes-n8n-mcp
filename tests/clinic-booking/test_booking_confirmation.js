const fs=require('fs');
const path=require('path');
const workflows=path.resolve(__dirname,'../..','workflows');
const docs={w04:JSON.parse(fs.readFileSync(path.join(workflows,'04-create-appointment.json'),'utf8')),w12:JSON.parse(fs.readFileSync(path.join(workflows,'12-select-slot-and-create-booking.json'),'utf8'))};
const get=(doc,name)=>doc.nodes.find(n=>n.name===name).parameters.jsCode;
function run(code,json,refs={},rows=[]){
 const $=name=>({first:()=>({json:refs[name]})});
 const $input={all:()=>rows.map(value=>({json:value})),first:()=>({json:rows[0]??json})};
 return new Function('$json','$','$input',code)(json,$,$input)[0].json;
}
let failures=0;const results=[];
function test(name,fn){try{fn();results.push({name,pass:true});}catch(e){failures++;results.push({name,pass:false,error:e.message});}}
function eq(actual,expected){if(actual!==expected)throw new Error(JSON.stringify({actual,expected}));}
const state={stage:'awaiting_slot',context_json:JSON.stringify({service_id:'demo-dental-cleaning',service_name_ar:'تنظيف الأسنان',slots:[{service_id:'demo-dental-cleaning',doctor_id:'demo-dr-ahmed',doctor_name:'د. أحمد التجريبي',start_at:'2026-09-20T09:30:00+03:00',end_at:'2026-09-20T07:15:00.000Z'}]})};
const request={phone:'966500000000',text:'1',conversation_state:state};
const valid=run(get(docs.w12,'Validate Slot Choice'),request);
test('اختيار الوقت يحمل أسماء الخدمة والطبيب',()=>{eq(valid.service_name_ar,'تنظيف الأسنان');eq(valid.doctor_name,'د. أحمد التجريبي');});
const prepared=run(get(docs.w04,'Validate Slot and Prepare Booking'),[],{'When Executed by Another Workflow':valid});
test('الحجز النهائي مؤكد مباشرة',()=>eq(prepared.status,'confirmed'));
test('رفض الوقت الماضي قبل الحجز',()=>{
 const past={...valid,start_at:'2020-01-01T09:30:00+03:00',end_at:'2020-01-01T10:15:00+03:00'};
 const out=run(get(docs.w04,'Validate Slot and Prepare Booking'),[],{'When Executed by Another Workflow':past});
 eq(out.can_book,false);eq(out.reason,'past_slot');
});
test('الحجز يمر عبر الحاجز الذري',()=>{
 const names=docs.w04.nodes.map(n=>n.name);
 if(!names.includes('Reserve Slot Atomically')||!names.includes('Slot Was Reserved'))throw new Error('atomic lock nodes missing');
 const reserveNode=docs.w04.nodes.find(n=>n.name==='Reserve Slot Atomically');
 if(!String(reserveNode.parameters.jsonBody).includes('end_at'))throw new Error('atomic lock must receive end_at');
 eq(docs.w04.connections['Slot Is Still Available'].main[0][0].node,'Reserve Slot Atomically');
 eq(docs.w04.connections['Reserve Slot Atomically'].main[0][0].node,'Slot Was Reserved');
});
const confirmation=run(get(docs.w04,'Format Booking Confirmation'),{row:'ignored'},{'Validate Slot and Prepare Booking':prepared});
test('رسالة التأكيد تعرض التفاصيل',()=>{
 eq(confirmation.booking_created,true);eq(confirmation.status,'confirmed');
 for(const value of [prepared.appointment_id,'تنظيف الأسنان','د. أحمد التجريبي','الأحد','09:30','مؤكد'])if(!confirmation.reply.includes(value))throw new Error('missing '+value);
});
const completed=run(get(docs.w12,'Prepare Completed Booking State'),{}, {'Create Appointment Safely':confirmation,'When Executed by Another Workflow':request});
test('حالة المحادثة لا تنتهي بعد الحجز',()=>{eq(completed.stage,'main_menu');eq(completed.expires_at,null);eq(JSON.parse(completed.context_json).last_appointment_id,prepared.appointment_id);});
console.log(JSON.stringify({total:results.length,failures,results},null,2));
process.exitCode=failures?1:0;
