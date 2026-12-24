"""Staging only. Prepare a change set without execution. Never log templates, policies, credentials or URLs."""
import base64
import hashlib
import io
import json
import sys

STACK = 'bibletags-data-staging'
REGION = 'us-east-1'


def check(value, message):
    if not value:
        raise SystemExit('STOP: ' + message)


def original_handler(name, configured, archive):
    direct = {'Api':'app.handler', 'Crons':'crons.handler'}[name]
    if configured == direct:
        return direct
    wrapper = 's_' + name.lower()
    check(configured == wrapper+'.handler', name+' unrecognized previous handler')
    # Inspect only the expected file, without executing or printing old code.
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        file = wrapper+'.js'
        check(z.namelist().count(file)==1 and z.getinfo(file).file_size < 1024*1024,
              name+' invalid wrapper file')
        source = z.read(file)
        entry = direct.split('.')[0]+'.js'
        check(entry in z.namelist() and
              ("require('./"+entry+"')").encode() in source and
              b'serverlessSDK.handler(userHandler.handler,' in source,
              name+' wrapper target mismatch')
    return direct


def inspect(client, account):
    check(client('sts').get_caller_identity()['Account'] == account, 'wrong AWS account')
    cf = client('cloudformation')
    stack = cf.describe_stacks(StackName=STACK)['Stacks'][0]
    print('Stack', stack['StackStatus'], 'service role', bool(stack.get('RoleARN')))
    check(stack['StackStatus'] == 'UPDATE_ROLLBACK_COMPLETE', 'unexpected stack state')
    inventory = {r['LogicalResourceId']:r['PhysicalResourceId'] for r in
                 cf.list_stack_resources(StackName=STACK)['StackResourceSummaries']}
    rule = inventory['CronsEventsRuleSchedule1']
    check(rule.startswith(STACK+'-'), 'unexpected schedule')
    events = client('events')
    check(events.describe_rule(Name=rule)['State'] == 'DISABLED', 'schedule not disabled')
    targets = events.list_targets_by_rule(Rule=rule)['Targets']
    arn = f'arn:aws:lambda:{REGION}:{account}:function:{STACK}-'
    check([t['Arn'] for t in targets] == [arn+'crons'], 'unexpected schedule targets')
    target = client('apigatewayv2').get_integration(
        ApiId=inventory['HttpApi'], IntegrationId=inventory['HttpApiIntegrationApi'])
    check(target['IntegrationUri'] == arn+'api', 'unexpected integration')
    print('Schedule disabled and API target verified')
    template = cf.get_template(StackName=STACK, TemplateStage='Original')['TemplateBody']
    if isinstance(template, str):
        template = json.loads(template)
    resources = template['Resources']
    print('Template bytes', len(json.dumps(template).encode()), 'parameters', len(template.get('Parameters',{})))
    bucket = inventory['ServerlessDeploymentBucket']
    check(bucket.startswith(STACK+'-serverlessdeploymentbucket-'), 'unexpected archive bucket')
    hashes = {}
    archives = {}
    functions = client('lambda')
    for name in ['Api','Crons']:
        key = name+'LambdaFunction'
        p = resources[key]['Properties']
        fn = STACK+'-'+name.lower()
        check(p['FunctionName'] == inventory[key] == fn, 'unexpected name')
        for candidate in [fn,fn+'-v2']:
            try:
                functions.get_function_configuration(FunctionName=candidate)
            except functions.exceptions.ResourceNotFoundException:
                continue
            raise SystemExit('STOP: function already exists ' + candidate)
        env = p['Environment']['Variables']
        check(env.get('STAGE') == 'staging', 'stage not confirmed')
        print(name,'properties',sorted(p),'staging',True,
              'DB fields present',all(bool(env.get(k)) for k in ['RDS_USERNAME','RDS_PASSWORD']),
              'static AWS overrides',any(k.startswith('AWS_') and k.endswith('_OVERRIDE') for k in env),
              'legacy role',p.get('Role')==f'arn:aws:iam::{account}:role/bibletags-data')
        print(name,'dependent resources',[k for k,v in resources.items() if key in json.dumps(v)],
              'output keys',[k for k in template.get('Outputs',{}) if k.startswith(name)])
        code = p['Code']
        check(code['S3Bucket'] == {'Ref':'ServerlessDeploymentBucket'} and
              code['S3Key'].startswith('serverless/bibletags-data/staging/'), 'unexpected archive source')
        obj = code['S3Key']
        if obj not in hashes:
            stream = client('s3').get_object(Bucket=bucket, Key=obj, ExpectedBucketOwner=account)['Body']
            archives[obj] = stream.read()
            digest = hashlib.sha256(archives[obj])
            hashes[obj] = base64.b64encode(digest.digest()).decode()
        version = template['Outputs'][key+'QualifiedArn']['Value']['Ref']
        v = resources[version]
        print(name,'version retained',v.get('DeletionPolicy')=='Retain',
              'archive matches version',v['Properties'].get('CodeSha256')==hashes[obj])
        check(v.get('DeletionPolicy')=='Retain' and v['Properties'].get('CodeSha256')==hashes[obj],
              'unverified existing version')
        target_handler = original_handler(name,p['Handler'],archives[obj])
        print(name,'verified handler',p['Handler'],'->',target_handler)
        # Normalize only this in-memory migration input after proving equivalence.
        p['Handler'] = target_handler
    check(not stack.get('RoleARN') and not template.get('Parameters') and not template.get('Transform'),
          'unexpected template or service role')
    return stack['StackId'], inventory, template


import copy
import time
import uuid
import zipfile

DIGEST = '8d9da6e9a2f5419e582a26a778057c81c2f6b4fea245fad315fcc6514acda429'
OBJECT = 'native/staging/' + DIGEST + '.zip'
RULE = 'CronsEventsRuleSchedule1'
ROUTE = 'HttpApiIntegrationApi'


def resource(kind, **props):
    return {'Type': 'AWS::'+kind, 'Properties':props}


def attr(name, prop='Arn'):
    return {'Fn::GetAtt':[name,prop]}


def prepare(original, account, version_id=None):
    template = copy.deepcopy(original)
    r = template['Resources']
    check(not any(k.startswith('Recovery') for k in r), 'already prepared')
    rule = r[RULE]['Properties']
    check(rule['ScheduleExpression']=='rate(1 minute)' and len(rule['Targets'])==1,
          'unexpected schedule')
    rule['State'] = 'DISABLED'
    for name, handler, permission in [('Api','app.handler','ApiLambdaPermissionHttpApi'),
                                      ('Crons','crons.handler','CronsLambdaPermissionEventsRuleSchedule1')]:
        key = name+'LambdaFunction'
        prefix = 'Recovery'+name
        fn = STACK+'-'+name.lower()+'-v2'
        old = r.pop(key)
        p = old['Properties']
        check(old['Type']=='AWS::Lambda::Function',name+' resource type')
        check(p['Handler']==handler,name+' handler')
        check(p['FunctionName']==fn[:-3],name+' function name')
        check(p['Role']==f'arn:aws:iam::{account}:role/bibletags-data',name+' role')
        check(set(p)==set('Code Environment FunctionName Handler MemorySize Role Runtime Timeout'.split()),
              name+' property set')
        env = p['Environment']['Variables']
        allowed = {'STAGE','RDS_USERNAME','RDS_PASSWORD','AUTH_JWT_SECRET'}
        check(env.get('STAGE')=='staging' and env.get('RDS_USERNAME') and env.get('RDS_PASSWORD')
              and not set(env)-allowed-{'AWS_ACCESS_KEY_ID_OVERRIDE','AWS_SECRET_ACCESS_KEY_OVERRIDE'},
              'unexpected environment')
        clean = {k:v for k,v in env.items() if k in allowed}
        check(r.pop(permission)['Type']=='AWS::Lambda::Permission','unexpected invoke permission')
        output = template['Outputs'][key+'QualifiedArn']
        oldver = output['Value']['Ref']
        check(oldver.startswith(name+'LambdaVersion') and r.pop(oldver)['Type']=='AWS::Lambda::Version',
              'unexpected prior version')
        log = prefix+'Logs'
        r[log] = resource('Logs::LogGroup',LogGroupName='/aws/lambda/'+fn,RetentionInDays=14)
        role = prefix+'Role'
        r[role] = resource('IAM::Role', AssumeRolePolicyDocument={
            'Version':'2012-10-17','Statement':[dict(Effect='Allow',Action='sts:AssumeRole',
                Principal={'Service':'lambda.amazonaws.com'})]},
            Policies=[dict(PolicyName='WriteOwnLogs',PolicyDocument={'Version':'2012-10-17',
                'Statement':[dict(Effect='Allow',Action=['logs:CreateLogStream','logs:PutLogEvents'],
                                  Resource=attr(log))]})])
        code = {'S3Bucket':{'Ref':'ServerlessDeploymentBucket'},'S3Key':OBJECT}
        if version_id and version_id!='null':
            code['S3ObjectVersion']=version_id
        function = prefix+'Function'
        r[function] = resource('Lambda::Function', FunctionName=fn, Code=code, Handler=handler,
            Runtime='nodejs24.x', Environment={'Variables':clean}, Role=attr(role),
            Timeout=p['Timeout'],MemorySize=p['MemorySize'])
        version = prefix+'Version'+DIGEST
        r[version] = resource('Lambda::Version',FunctionName={'Ref':function},
                              CodeSha256=base64.b64encode(bytes.fromhex(DIGEST)).decode())
        r[version]['DeletionPolicy']='Retain'
        output['Value']={'Ref':version}
        alias = prefix+'Alias'
        r[alias] = resource('Lambda::Alias',Name='reviewed',FunctionName={'Ref':function},
                            FunctionVersion=attr(version,'Version'))
        invoke = prefix+'Invoke'
        if name=='Api':
            principal = 'apigateway.amazonaws.com'
            source = {'Fn::Sub':'arn:${AWS::Partition}:execute-api:${AWS::Region}:${AWS::AccountId}:${HttpApi}/*/*'}
            check('ApiLambdaFunction' in json.dumps(r[ROUTE]['Properties']['IntegrationUri']),
                  'unexpected integration reference')
            r[ROUTE]['Properties']['IntegrationUri']={'Ref':alias}
            deps=r[ROUTE].get('DependsOn',[])
            if isinstance(deps,str):
                deps=[deps]
            r[ROUTE]['DependsOn']=deps+[invoke]
        else:
            principal = 'events.amazonaws.com'
            source = attr(RULE)
            check('CronsLambdaFunction' in json.dumps(rule['Targets'][0]['Arn']), 'unexpected event reference')
            rule['Targets'][0]['Arn']={'Ref':alias}
        r[invoke] = resource('Lambda::Permission',Action='lambda:InvokeFunction',
                             FunctionName={'Ref':alias},Principal=principal,SourceArn=source)
        for removed in (key,permission,oldver):
            check('"'+removed+'"' not in json.dumps(template), 'unexpected remaining reference')
    return template


def verify(old, new, changes):
    before,after=old['Resources'],new['Resources']
    expected={k:'Remove' for k in before.keys()-after.keys()}
    expected.update({k:'Add' for k in after.keys()-before.keys()})
    expected.update({RULE:'Modify',ROUTE:'Modify'})
    check(len(changes)==len(expected), 'unexpected change count')
    for item in changes:
        c=item['ResourceChange']
        key=c['LogicalResourceId']
        check(expected.pop(key,None)==c['Action'], 'unexpected resource change')
        check(c['ResourceType']==(after.get(key) or before[key])['Type'], 'resource type mismatch')
        if c['Action']=='Modify':
            check(c['Replacement']=='False','replacement requested')
        print(c['Action'],key)
    check(not expected,'incomplete change set')


def run(client, account, path):
    with zipfile.ZipFile(path) as z:
        check(z.namelist()==['bibletags.zip'] and z.getinfo('bibletags.zip').file_size==34073820,
              'use the original GitHub artifact ZIP')
        package=z.read('bibletags.zip')
    digest=hashlib.sha256(package).digest()
    check(digest.hex()==DIGEST,'wrong package')
    stack,ids,old=inspect(client, account)
    check(stack.startswith(f'arn:aws:cloudformation:{REGION}:{account}:stack/{STACK}/'),'wrong stack')
    prepare(old,account)
    bucket=ids['ServerlessDeploymentBucket']
    s3=client('s3')
    destination=dict(Bucket=bucket, Key=OBJECT, ExpectedBucketOwner=account)
    try:
        s3.put_object(**destination,Body=package,IfNoneMatch='*',
                      ChecksumSHA256=base64.b64encode(digest).decode())
    except Exception as e:
        if getattr(e,'response',{}).get('Error',{}).get('Code')!='PreconditionFailed':
            raise
    saved=s3.get_object(**destination)
    check(hashlib.sha256(saved['Body'].read()).digest()==digest,'uploaded checksum mismatch')
    print('Verified staging ZIP',DIGEST)
    new=prepare(old,account,saved.get('VersionId'))
    cf=client('cloudformation')
    body=json.dumps(new,separators=(',',':'))
    check(len(body.encode())<51200,'template too large')
    check(client('events').describe_rule(Name=ids[RULE])['State']=='DISABLED','schedule changed')
    change=cf.create_change_set(StackName=stack,ChangeSetName='recover-'+uuid.uuid4().hex,
             ChangeSetType='UPDATE',Capabilities=['CAPABILITY_NAMED_IAM'],TemplateBody=body)['Id']
    print('Pending review only',change)
    args=dict(StackName=stack,ChangeSetName=change)
    for _ in range(60):
        plan=cf.describe_change_set(**args)
        if plan['Status'] not in ['CREATE_PENDING','CREATE_IN_PROGRESS']:
            break
        time.sleep(3)
    check(plan['Status']=='CREATE_COMPLETE' and plan['ExecutionStatus']=='AVAILABLE'
          and plan['StackId']==stack and not plan.get('NextToken'),'plan unavailable, inspect in console')
    actual=cf.get_template(**args,TemplateStage='Original')['TemplateBody']
    if isinstance(actual,str):
        actual=json.loads(actual)
    check(actual==new,'template mismatch')
    verify(old,new,plan['Changes'])
    print('Verified staging plan. Schedule DISABLED. Awaiting manual review.')


if __name__=='__main__':
    import boto3
    try:
        run(lambda name:boto3.client(name,region_name=REGION),sys.argv[1],sys.argv[2])
    except Exception as error:
        print('STOP',type(error).__name__,getattr(error,'operation_name',''),
              (getattr(error,'response',None) or {}).get('Error',{}).get('Code',''))
        sys.exit(1)
