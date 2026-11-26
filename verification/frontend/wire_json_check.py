"""Verify JS/Python JSON-number interoperability on an existing synthetic QA case.

Credentials are environment-only. Creates isolated review IDs, never edits existing reviews.
"""
import json
import os
from pathlib import Path
import uuid
import httpx


def javascript_numbers(value):
    if isinstance(value,dict):return {key:javascript_numbers(item) for key,item in value.items()}
    if isinstance(value,list):return [javascript_numbers(item) for item in value]
    if type(value) is float and value.is_integer():return int(value)
    return value


def main():
    output=Path(__file__).parent/'20261124'
    manifest=json.loads((output/'live-result.json').read_text(encoding='utf-8'))
    with httpx.Client(base_url=manifest['base_url'],timeout=120) as client:
        auth=client.post('/auth/login',json={'email':os.environ['PACS_QA_EMAIL'],'password':os.environ['PACS_QA_PASSWORD']})
        auth.raise_for_status();client.headers['Authorization']='Bearer '+auth.json()['id_token']
        source=f'/studies/{manifest["study_id"]}/series/{manifest["series_id"]}/instances/{manifest["sop_uid"]}/frames/0/context'
        response=client.get(source,params={'issuer':manifest['issuer'],'patient_id':manifest['patient_id']});response.raise_for_status();context=response.json()
        results={}
        for label,transform in [('python_json',lambda v:v),('javascript_json',javascript_numbers)]:
            draft={'schema':'pacs_review_v1','review_id':uuid.uuid4().hex,'source_ref':context['source_ref'],'annotations':[],'roi':None,'roi_statistics':None,'processing':None,'display_mapping':transform(context['display_mapping'])}
            result=client.post('/reviews',json={'draft':draft,'expected_version':None,'operation_id':uuid.uuid4().hex})
            payload=result.json();results[label]={'http':result.status_code,'status':payload.get('status',payload.get('detail',{}).get('status')),'code':payload.get('code',payload.get('detail',{}).get('code'))}
        (output/'wire-json-result.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
        print(json.dumps(results,indent=2))


if __name__=='__main__':main()
