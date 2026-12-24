"""Staging code releases only. Appended to the baseline checks by build_deploy.py."""
import datetime, http.client, re, time

def current(lam, number):
    check(re.fullmatch('[1-9][0-9]*',number))
    config=lam.get_function_configuration(FunctionName=ARN,Qualifier=number)
    check(config['Version']==number and config['Environment']['Variables']['STAGE']=='staging')
    return base64.b64decode(config['CodeSha256'],validate=True).hex()

def inspect(lam):
    cf=boto3.client('cloudformation')
    stack=cf.describe_stacks(StackName=STACK)['Stacks'][0]
    check(stack['StackStatus']=='UPDATE_COMPLETE' and not stack.get('RoleARN'))
    result=cf.list_stack_resources(StackName=STACK)
    check(not result.get('NextToken'))
    ids={r['LogicalResourceId']:r.get('PhysicalResourceId') for r in result['StackResourceSummaries']}
    check(ids['RecoveryApiVersion'+SHA]==ARN+':1' and ids['ServerlessDeploymentBucket']==BUCKET)
    check(ids['CronsEventsRuleSchedule1']==RULE and boto3.client('events').describe_rule(Name=RULE)['State']=='DISABLED')
    check(ids['HttpApi']=='z2pjb7a9jj' and ids['HttpApiIntegrationApi']=='35n8x3b')
    route=boto3.client('apigatewayv2').get_integration(ApiId='z2pjb7a9jj',IntegrationId='35n8x3b')
    check(route['IntegrationUri']==ARN+':reviewed')
    a=lam.get_alias(FunctionName=ARN,Name='reviewed')
    check(not a.get('RoutingConfig',{}).get('AdditionalVersionWeights'))
    v=a['FunctionVersion']
    sha=current(lam,v)
    if a.get('Description'):
        m=json.loads(a['Description'])
        check((m['v'],m['sha'])==(v,sha))
    else:
        check(v=='1' and sha==SHA)
    return a,sha

def publish(lam,digest,commit):
    latest=lam.get_function_configuration(FunctionName=ARN)
    check(latest['LastUpdateStatus']=='Successful' and latest['Environment']['Variables']['STAGE']=='staging')
    check(latest['Handler']=='app.handler' and latest['Runtime']=='nodejs24.x')
    obj=boto3.client('s3').get_object(Bucket=BUCKET,Key='native/candidates/'+digest+'.zip',ExpectedBucketOwner=ACCOUNT)
    check(0<obj['ContentLength']<50*1024*1024)
    payload=obj['Body'].read()
    check(hashlib.sha256(payload).hexdigest()==digest)
    # A retry after a failed probe may already have a published version.
    if base64.b64decode(latest['CodeSha256']).hex()==digest:
        for page in lam.get_paginator('list_versions_by_function').paginate(FunctionName=ARN):
            for config in page['Versions']:
                if config['Version']!='$LATEST' and config['CodeSha256']==latest['CodeSha256']:
                    return config['Version']
    result=lam.update_function_code(FunctionName=ARN,RevisionId=latest['RevisionId'],
                                    ZipFile=payload,Publish=True)
    number=result['Version']
    check(re.fullmatch('[1-9][0-9]*',number) and base64.b64decode(result['CodeSha256']).hex()==digest)
    return number

def health():
    for attempt in range(3):
        conn=http.client.HTTPSConnection(HOST,timeout=10)
        try:
            conn.request('POST','/graphql',BODY,{'Content-Type':'application/json','Cache-Control':'no-cache'})
            res=conn.getresponse()
            check(res.status==200)
            data=json.loads(res.read(65536))
            rows=data['data']['chapter']
            check(not data.get('errors') and len(rows)==31 and
                  {r['id'] for r in rows}=={f'01001{i:03}-lxx' for i in range(1,32)})
            return
        except Exception:
            if attempt==2:
                raise
            time.sleep(2)
        finally:
            conn.close()

def promote(lam,before,oldsha,number,digest):
    target=dict(FunctionName=ARN,Name='reviewed')
    stamp=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
    desc=json.dumps(dict(v=number,sha=digest,prev=[before['FunctionVersion'],oldsha],
                         last=dict(action='deploy',at=stamp)),separators=(',',':'))
    try:
        after=lam.update_alias(**target,RevisionId=before['RevisionId'],FunctionVersion=number,Description=desc)
    except Exception:
        after=lam.get_alias(**target)
        check(after.get('Description')==desc and after['FunctionVersion']==number)
    try:
        time.sleep(3)
        health()
    except Exception:
        lam.update_alias(**target,RevisionId=after['RevisionId'],FunctionVersion=before['FunctionVersion'],
                         Description=before.get('Description',''))
        health()
        return 'restored'
    check(lam.get_alias(**target)['RevisionId']==after['RevisionId'])
    return 'deployed'

def release(event,context):
    if event==dict(mode='check',digest=SHA):
        return handler(event,context)
    phase='input'
    try:
        check(set(event)=={'mode','digest','commit'} and event['mode']=='deploy')
        digest=event['digest']
        check(re.fullmatch('[0-9a-f]{64}',digest) and re.fullmatch('[0-9a-f]{40}',event['commit']))
        print('staging',event['commit'],digest)
        phase='inventory'
        lam=boto3.client('lambda')
        before,oldsha=inspect(lam)
        phase='baseline'
        probe(lam,before['FunctionVersion'])
        if oldsha==digest:
            health()
            return dict(result='unchanged',version=before['FunctionVersion'])
        phase='publish'
        number=publish(lam,digest,event['commit'])
        for _ in range(25):
            config=lam.get_function_configuration(FunctionName=ARN,Qualifier=number)
            if config['State']=='Active':
                break
            check(config['State']=='Pending')
            time.sleep(3)
        else:
            raise ValueError('candidate timeout')
        phase='candidate'
        check(current(lam,number)==digest)
        probe(lam,number)
        check(inspect(lam)[0]['RevisionId']==before['RevisionId'])
        check(context.get_remaining_time_in_millis()>150000)
        phase='switch'
        outcome=promote(lam,before,oldsha,number,digest)
        return dict(result=outcome,version=before['FunctionVersion'] if outcome=='restored' else number)
    except Exception as error:
        print('stopped',phase,type(error).__name__)
        return dict(result='stopped',phase=phase)
