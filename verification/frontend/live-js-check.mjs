// Run with Node 24. Credentials are environment-only; creates one isolated synthetic review.
import fs from 'node:fs/promises';
import { encodeRequest,extractDisplayMapping } from '../../frontend/src/canonical-json.ts';
const output=new URL('./20261124/',import.meta.url);
const manifest=JSON.parse(await fs.readFile(new URL('live-result.json',output),'utf8'));
let token='';
async function request(path,body){const response=await fetch(manifest.base_url+path,{method:body===undefined?'GET':'POST',headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},body:body===undefined?undefined:encodeRequest(path,body),signal:AbortSignal.timeout(120000)});if(!response.ok)throw new Error(`${path.split('?')[0]} HTTP ${response.status}`);return response;}
const result={synthetic:true,canonical_mapping_preserved:false,roi_processing_saved:false,processing_restored:false,failure:null};
try{
  const auth=await(await request('/auth/login',{email:process.env.PACS_QA_EMAIL,password:process.env.PACS_QA_PASSWORD})).json();token=auth.id_token;
  const path=`/studies/${manifest.study_id}/series/${manifest.series_id}/instances/${manifest.sop_uid}/frames/0/context?`+new URLSearchParams({issuer:manifest.issuer,patient_id:manifest.patient_id});
  const raw=await(await request(path)).text(),context=JSON.parse(raw),wire=extractDisplayMapping(raw);
  const evaluation=await(await request('/roi/evaluate',{source_ref:context.source_ref,roi:[10,10,30,30],algorithm_id:'gaussian_blur',parameters:{radius:1}})).json();
  const draft={schema:'pacs_review_v1',review_id:crypto.randomUUID().replaceAll('-',''),source_ref:context.source_ref,annotations:[],roi:evaluation.roi,roi_statistics:evaluation.roi_statistics,processing:evaluation.processing,display_mapping:context.display_mapping};
  const pending={draft,expected_version:null,operation_id:crypto.randomUUID().replaceAll('-',''),wire_display_mapping:wire};
  const saved=await(await request('/reviews',pending)).json();if(saved.status!=='saved')throw new Error('Review was not saved');result.roi_processing_saved=true;result.canonical_mapping_preserved=true;
  const reused=await(await request('/reviews',pending)).json();if(reused.status!=='reused')throw new Error('Idempotent retry was not reused');result.identical_js_retry_reused=true;
  const loaded=await(await request(`/reviews/${draft.review_id}/load`,{source_ref:draft.source_ref})).json();if(loaded.processing_result.result_png_base64!==evaluation.result_png_base64)throw new Error('Saved result bytes differ');result.processing_restored=true;result.review_id=draft.review_id;
}catch(error){result.failure=error.message;process.exitCode=1;}
await fs.writeFile(new URL('live-js-result.json',output),JSON.stringify(result,null,2));console.log(JSON.stringify(result,null,2));
