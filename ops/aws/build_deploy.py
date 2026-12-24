import json,copy
from build_rehearsal import root,template,code,allow,fn,ns
out=copy.deepcopy(template)
out['Description']='BibleTags staging API release controller with candidate checks and automatic recovery'
r=out['Resources']
source=code.replace('def probe(lam):',"def probe(lam,number='1'):").replace("Qualifier='1'","Qualifier=number").replace("response['ExecutedVersion']=='1'","response['ExecutedVersion']==number")
source+='\n'+(root/'deploy.py').read_text()
compile(source,'index.py','exec')
r['Controller']['Properties'].update(Handler='index.release',Timeout=420,MemorySize=768,Code=dict(ZipFile=source))
prefix='arn:aws:s3:::'+ns['BUCKET']+'/native/candidates/*.zip'
def rules(obj):
    return obj['PolicyDocument']['Statement']
rules(r['InvokeGrant']['Properties']).append(dict(allow('s3:PutObject',prefix),Condition={'StringEquals':{'s3:ResourceAccount':ns['ACCOUNT'],'s3:if-none-match':'*'}}))
rules(r['Runner']['Properties']['Policies'][0]).extend([
    allow('s3:GetObject',prefix),
    allow(['lambda:UpdateFunctionCode','lambda:PublishVersion','lambda:UpdateAlias','lambda:ListVersionsByFunction'],fn),
    allow('lambda:GetFunctionConfiguration',[fn,fn+':*']),
    allow('lambda:InvokeFunction',fn+':*')])
if __name__=='__main__':
    (root/'deployment.json').write_text(json.dumps(out,indent=2)+'\n')
