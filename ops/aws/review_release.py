"""Prepare two owner-reviewed change sets only. Never execute or print stack templates."""
from pathlib import Path
import hashlib,json,uuid

def require(ok,reason):
    if not ok:
        raise SystemExit('STOP '+reason)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def fingerprint(t):
    return digest(json.dumps(t,sort_keys=True).encode())

PLANS=[
    ('BiblearcReleaseDeskUnified','unified*.json','8eb1c65b741b4ae75a9779da6a26c142b10574fde6b3d8a9ebcc6c123e5446d5','8d7046ea99f3004000294594f48773373c312974300b5f08adc22b3389fab6c5',{'Switcher','Control','Backend','Invoke'}),
    ('BibleTagsStagingAutomation','deployment.json','eec641744ac5403e7573d0c3a7c0df320e037f87b12035cfa1baf2204b79593b','cf1fe21047dbdf2f0ed4c74d331e00fca7cac256cb7f28ef7c798b892a8d8ecc',{'Controller','Runner','InvokeGrant'})]

def prepare(cf,name,pattern,base,new,allowed):
    stack=cf.describe_stacks(StackName=name)['Stacks'][0]
    require(stack['StackStatus'] in ('CREATE_COMPLETE','UPDATE_COMPLETE','UPDATE_ROLLBACK_COMPLETE'),name+' status')
    if name=='BiblearcReleaseDeskUnified':
        require(any(v['OutputKey']=='OwnerPool' and v['OutputValue']=='us-east-1_8pHjVutmo' for v in stack['Outputs']),'owner pool')
    old=cf.get_template(StackName=stack['StackId'],TemplateStage='Original')['TemplateBody']
    if isinstance(old,str):
        old=json.loads(old)
    require(fingerprint(old)==base,name+' installed template differs')
    data=next((p.read_bytes() for p in Path('.').glob(pattern) if p.is_file() and digest(p.read_bytes())==new),None)
    require(data,name+' missing matching '+pattern)
    return dict(StackName=stack['StackId'],ChangeSetType='UPDATE',ChangeSetName='tags-release-'+uuid.uuid4().hex,
        TemplateBody=data.decode(),Parameters=[dict(ParameterKey=k,UsePreviousValue=True) for k in old.get('Parameters',{})],
        Capabilities=['CAPABILITY_IAM'])

def run():
    import boto3
    session=boto3.Session(region_name='us-east-1')
    require(session.client('sts').get_caller_identity()['Account']=='572013440289','account')
    cf=session.client('cloudformation')
    plans=[prepare(cf,*p) for p in PLANS]
    for (name,_,_,_,allowed),args in zip(PLANS,plans):
        arn=cf.create_change_set(**args)['Id']
        print(name,'Pending review only',arn,flush=True)
        cf.get_waiter('change_set_create_complete').wait(ChangeSetName=arn,WaiterConfig=dict(Delay=5,MaxAttempts=40))
        result=cf.describe_change_set(ChangeSetName=arn)
        require(not result.get('NextToken') and result['ExecutionStatus']=='AVAILABLE','plan incomplete')
        for item in result['Changes']:
            r=item['ResourceChange']
            key=r['LogicalResourceId']
            print(key,r['Action'],r.get('Replacement'),[(d['Target'].get('Name'),d.get('ChangeSource'),d.get('CausingEntity')) for d in r.get('Details',[])])
            require(key in allowed and r['Action']=='Modify' and (r.get('Replacement')=='False' or
                    (key=='Invoke' and r.get('Replacement')=='Conditional')),'unexpected change')
    print('Pending review. Neither update executed.')

if __name__=='__main__':
    run()
