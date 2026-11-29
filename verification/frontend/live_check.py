"""Opt-in live synthetic integration verification; credentials are environment-only.

Creates a new, clearly named synthetic study. Never edits existing patient data,
changes roles, deploys rules or deletes records. Leaves test records for review.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import argparse
import json
import os
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import httpx
import numpy as np
from tests.test_mpr_volume import series


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',required=True)
    parser.add_argument('--allow-server-writes',action='store_true')
    parser.add_argument('--slices',type=int,default=55)
    args=parser.parse_args()
    if not args.allow_server_writes: parser.error('Explicit --allow-server-writes is required')
    if not 2<=args.slices<=55: parser.error('Use 2..55 synthetic slices')
    email,password=os.environ.get('PACS_QA_EMAIL'),os.environ.get('PACS_QA_PASSWORD')
    if not email or not password: parser.error('Set PACS_QA_EMAIL and PACS_QA_PASSWORD in this process only')
    output=Path(__file__).parent/'20261124'
    samples=output/'live-dicom'
    samples.mkdir(parents=True,exist_ok=True)
    report={'base_url':args.base_url,'synthetic':True,'checks':{},'failure':None}
    client=httpx.Client(base_url=args.base_url.rstrip('/'),timeout=120,follow_redirects=False)
    def call(method,path,expected=(200,),**kwargs):
        response=client.request(method,path,**kwargs)
        if response.status_code not in expected:
            raise RuntimeError(f'{method} {path.split("?")[0]} returned HTTP {response.status_code}')
        return response
    try:
        auth=call('POST','/auth/login',json={'email':email,'password':password}).json()
        client.headers['Authorization']='Bearer '+auth['id_token']
        me=call('GET','/auth/me').json();assert me['uid']==auth['uid']
        report['checks']['firebase_login']=True
        report['checks']['server_role']=me['role']
        roles=client.get('/admin/roles')
        report['checks']['role_lookup_http']=roles.status_code
        assert roles.status_code==200 if me['role']=='admin' else roles.status_code in (200,403)
        status=call('GET','/dicomweb/status').json();assert status['ready']
        report['checks']['orthanc_ready']=True
        issuer='PACS-A-WEB-QA'
        run=uuid.uuid4().hex[:8]
        patient_id='A-WEB-QA-20261124-'+run
        study_uid='2.25.'+str(uuid.uuid4().int)
        series_uid='2.25.'+str(uuid.uuid4().int)
        report.update(patient_id=patient_id,issuer=issuer,study_id=study_uid,series_id=series_uid)
        def change(ds,k):
            y,x=np.mgrid[:128,:160];r=((x-80)/60)**2+((y-64)/48)**2
            pixels=np.full((128,160),24,np.uint16);pixels[r<1]=1070;pixels[(r>.8)&(r<1)]=1850
            pixels[((x-55)**2+(y-55)**2)<(14+int(5*np.sin(k/6)))**2]=750
            pixels[((x-100)**2+(y-55)**2)<16**2]=750;pixels[((x-80)**2+(y-95)**2)<10**2]=2200
            ds.PixelData=pixels.tobytes();ds.PatientID=patient_id;ds.IssuerOfPatientID=issuer;ds.PatientName='A-WEB^SYNTHETIC-QA'
            ds.StudyInstanceUID=study_uid;ds.SeriesInstanceUID=series_uid;ds.SOPInstanceUID='2.25.'+str(uuid.uuid4().int)
            ds.file_meta.MediaStorageSOPInstanceUID=ds.SOPInstanceUID;ds.StudyDate='20261124';ds.StudyDescription='A WEB LIVE SYNTHETIC - NOT CLINICAL'
            ds.SeriesDescription='A Web QA CT volume';ds.BurnedInAnnotation='NO'
        imports=series(count=args.slices,rows=128,columns=160,markers={},change=change,shuffle=False)[0]
        for i,item in enumerate(imports): (samples/f'qa-{i:03d}.dcm').write_bytes(item.original_bytes)
        call('POST','/patients',expected=(201,),json={'issuer':issuer,'patient_id':patient_id})
        call('POST','/studies',expected=(201,),json={'study_id':study_uid,'issuer':issuer,'patient_id':patient_id})
        call('POST',f'/studies/{study_uid}/series',expected=(201,),json={'series_id':series_uid,'modality':'CT','body_region':'HEAD'})
        report['checks']['firestore_create']=True
        prefix=f'/studies/{study_uid}/series/{series_uid}'
        archive=f'/dicomweb/studies/{study_uid}/series/{series_uid}'
        identity={'issuer':issuer,'patient_id':patient_id}
        def register(item):
            stow=call('POST','/dicomweb/studies',files={'file':(item.file_name,item.original_bytes,'application/dicom')}).json()
            assert stow['sha256']==sha256(item.original_bytes).hexdigest()
            imported=call('POST',archive+f'/instances/{item.sop_uid}/import',params=identity,json={}).json()
            assert imported['completed'],f'Original link incomplete: {imported.get("status")}'
            return item.sop_uid
        register(imports[0])
        completed=1
        print('Synthetic STOW/import: 1/'+str(len(imports)),flush=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            for future in as_completed([pool.submit(register,item) for item in imports[1:]]):
                future.result();completed+=1
                if completed%10==0 or completed==len(imports):print(f'Synthetic STOW/import: {completed}/{len(imports)}',flush=True)
        report['checks']['stow_wado_c_import_count']=completed
        instances=[];token='';pages=0
        while True:
            page=call('GET',prefix+'/instances',params={'page_token':token}).json();pages+=1;instances.extend(page['instances']);token=page.get('next_page_token','')
            if not token:break
        assert len(instances)==args.slices
        report['checks']['instance_pages']=pages
        first=imports[0];report['sop_uid']=first.sop_uid
        raw=call('GET',prefix+f'/instances/{first.sop_uid}/raw',params=identity).content
        archived=call('GET',archive+f'/instances/{first.sop_uid}/raw')
        assert raw==first.original_bytes==archived.content
        assert archived.headers['X-PACS-Source-SHA256']==sha256(raw).hexdigest()
        report['checks']['raw_sha256_roundtrip']=True
        context=call('GET',prefix+f'/instances/{first.sop_uid}/frames/0/context',params=identity).json()
        ref=context['source_ref'];assert ref['source_id']==sha256(raw).hexdigest();assert ref['project_id']=='pacs-3f4f6'
        report['checks']['canonical_frame_context']=True
        measure=call('POST','/measurements/evaluate',json={'source_ref':ref,'geometry':{'kind':'line','points':[[10,10],[13,14]]}}).json()
        assert measure['measurement']['pixel_value']==5
        profile=call('POST','/measurements/line-profile',json={'source_ref':ref,'geometry':{'kind':'line','points':[[10,10],[13,14]]}}).json();assert profile['sample_count']>0
        report['checks']['measurement_physical']=measure['measurement']['physical_value']
        report['checks']['profile_unit']=profile['unit']
        roi=call('POST','/roi/evaluate',json={'source_ref':ref,'roi':[10,10,30,30],'algorithm_id':'gaussian_blur','parameters':{'radius':1.0}}).json()
        assert roi['source_ref']==ref and roi['roi_statistics']['source_id']==ref['source_id'] and roi['result_png_base64']
        review={'schema':'pacs_review_v1','review_id':uuid.uuid4().hex,'source_ref':ref,'annotations':[],'roi':roi['roi'],'roi_statistics':roi['roi_statistics'],'processing':roi['processing'],'display_mapping':context['display_mapping']}
        request={'draft':review,'expected_version':None,'operation_id':uuid.uuid4().hex}
        saved=call('POST','/reviews',json=request).json();assert saved['status']=='saved'
        assert call('POST','/reviews',json=request).json()['status']=='reused'
        loaded=call('POST',f'/reviews/{review["review_id"]}/load',json={'source_ref':ref}).json()
        assert loaded['processing_result']['result_png_base64']==roi['result_png_base64'];assert loaded['processing_result']['compatibility']['status']=='supported'
        report['review_id']=review['review_id'];report['checks']['roi_processing_save_restore']=True
        draft={'schema':'pacs_report_v1','report_id':uuid.uuid4().hex,'study_id':study_uid,'author_uid':auth['uid'],'source_ref':ref,'note':'A WEB LIVE SYNTHETIC QA - NOT CLINICAL','annotations':[],'source_review_id':review['review_id'],'source_review_revision':saved['snapshot']['revision']}
        request={'draft':draft,'expected_version':None,'operation_id':uuid.uuid4().hex}
        saved_report=call('POST','/reports',json=request).json();assert saved_report['status']=='saved'
        assert call('POST','/reports',json=request).json()['status']=='reused'
        newer=deepcopy(request);newer['expected_version']=saved_report['current_version'];newer['operation_id']=uuid.uuid4().hex;newer['draft']['note']='A WEB LIVE SYNTHETIC QA - REVISION 2'
        second=call('POST','/reports',json=newer).json();assert second['snapshot']['revision']==2
        stale=deepcopy(newer);stale['operation_id']=uuid.uuid4().hex;stale['draft']['note']='SYNTHETIC STALE DRAFT MUST NOT REPLACE REV 2'
        assert client.post('/reports',json=stale).status_code==409
        pdf=call('POST',f'/reports/{draft["report_id"]}/pdf',json={'source_ref':ref,'revision':1}).content;assert pdf.startswith(b'%PDF-')
        (output/'live-report-rev1.pdf').write_bytes(pdf)
        report['report_id']=draft['report_id'];report['checks']['report_saved_reused_revision_conflict_pdf']=True
        bundle=call('POST',prefix+'/vtk-bundle',json={**identity,'dtype':'float32','include_scalars':True,'threshold':500}).json();assert bundle['slice_count']==args.slices
        fallback=call('POST',prefix+'/mpr-fallback',json={**identity,'plane':'axial','index':args.slices-1,'mode':'orthogonal'}).json();assert fallback['png_b64']
        report['checks']['vtk_slice_count']=bundle['slice_count'];report['checks']['vtk_dimensions']=bundle['vtk_image_data']['dimensions'];report['checks']['surface_points']=bundle['vtk_surface_points']['count'];report['checks']['last_slice_fallback']=True
        anon=call('POST','/export/anonymize',json={'source_ref':ref,'original_key':ref['source_id']+'.dcm','destination_label':'a_web_live_synthetic_qa'})
        report['checks']['anonymize_visual_review']=anon.headers['X-PACS-Requires-Visual-Review'];assert anon.content!=raw
        assert call('GET',prefix+f'/instances/{first.sop_uid}/raw',params=identity).content==raw
        audit=call('GET','/audit/events',params={'target_id':first.sop_uid}).json();assert any(event['action']=='anonymize_export' for event in audit['events'])
        report['checks']['anonymize_original_unchanged_audited']=True
        holds=call('GET','/holds').json();assert isinstance(holds['pending_holds'],list) and isinstance(holds['resolutions'],list)
        assert isinstance(call('GET','/holds/pending').json()['pending_holds'],list)
        report['checks']['pending_holds_and_resolutions_separate']=True
    except Exception as error:
        report['failure']=str(error)
        print('Verification stopped: '+str(error),flush=True)
    finally:
        client.close()
        (output/'live-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    if report['failure']:raise SystemExit(1)


if __name__=='__main__':main()
