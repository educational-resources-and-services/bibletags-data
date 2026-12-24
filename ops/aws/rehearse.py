"""Owner-installed first phase. No mutation permissions. Never return raw responses."""
import json, base64, uuid, hashlib
import boto3

REGION='us-east-1'
ACCOUNT='572013440289'
STACK='bibletags-data-staging'
ARN='arn:aws:lambda:'+REGION+':'+ACCOUNT+':function:'+STACK+'-api-v2'
BUCKET=STACK+'-serverlessdeploymentbucket-1eahuhoweuobo'
SHA='8d9da6e9a2f5419e582a26a778057c81c2f6b4fea245fad315fcc6514acda429'
KEY='native/staging/'+SHA+'.zip'
HOST='data.staging.bibletags.org'
RULE=STACK+'-CronsEventsRuleSchedule1-15IXWQ321LC2H'
BODY=json.dumps({'query':'query ReleaseCheck { chapter(bookId:1,chapter:1,versionId:"lxx"){id} }'})

def check(ok):
    if not ok:
        raise ValueError('verification stopped')

def probe(lam):
    event = dict(version='2.0', routeKey='$default', rawPath='/graphql', rawQueryString='',
                 headers={'host':HOST, 'content-type':'application/json', 'x-forwarded-proto':'https'},
                 requestContext=dict(domainName=HOST, requestId=str(uuid.uuid4()), stage='$default',
                                     http=dict(method='POST', path='/graphql', sourceIp='192.0.2.1')),
                 body=BODY, isBase64Encoded=False)
    response = lam.invoke(FunctionName=ARN, Qualifier='1', InvocationType='RequestResponse',
                          Payload=json.dumps(event).encode())
    check(not response.get('FunctionError') and response['ExecutedVersion']=='1')
    reply=json.loads(response['Payload'].read())
    check(reply['statusCode']==200)
    raw=reply['body']
    data=json.loads(base64.b64decode(raw) if reply.get('isBase64Encoded') else raw)
    rows=data['data']['chapter']
    check(not data.get('errors') and len(rows)==31 and
          {r['id'] for r in rows}=={f'01001{i:03}-lxx' for i in range(1,32)})

def handler(event, context):
    phase='input'
    try:
        check(event==dict(mode='check',digest=SHA))
        phase='stack'
        cf=boto3.client('cloudformation')
        stack=cf.describe_stacks(StackName=STACK)['Stacks'][0]
        check(stack['StackStatus']=='UPDATE_COMPLETE' and not stack.get('RoleARN'))
        result=cf.list_stack_resources(StackName=STACK)
        check(not result.get('NextToken'))
        ids={r['LogicalResourceId']:r.get('PhysicalResourceId') for r in result['StackResourceSummaries']}
        check(ids['RecoveryApiVersion'+SHA]==ARN+':1' and ids['ServerlessDeploymentBucket']==BUCKET)
        phase='schedule'
        check(ids['CronsEventsRuleSchedule1']==RULE and boto3.client('events').describe_rule(Name=RULE)['State']=='DISABLED')
        phase='routing'
        check(ids['HttpApi']=='z2pjb7a9jj' and ids['HttpApiIntegrationApi']=='35n8x3b')
        route=boto3.client('apigatewayv2').get_integration(ApiId='z2pjb7a9jj',IntegrationId='35n8x3b')
        check(route['IntegrationUri']==ARN+':reviewed')
        lam=boto3.client('lambda')
        target=dict(FunctionName=ARN,Name='reviewed')
        alias=lam.get_alias(**target)
        check(alias['FunctionVersion']=='1' and not alias.get('RoutingConfig',{}).get('AdditionalVersionWeights'))
        phase='archive'
        obj=boto3.client('s3').get_object(Bucket=BUCKET,Key=KEY,ExpectedBucketOwner=ACCOUNT)
        check(0<obj['ContentLength']<50*1024*1024)
        h=hashlib.sha256()
        for chunk in obj['Body'].iter_chunks(1024*1024):
            h.update(chunk)
        check(h.hexdigest()==SHA)
        phase='probe'
        probe(lam)
        phase='revision'
        check(lam.get_alias(**target)['RevisionId']==alias['RevisionId'])
        return {'result':'verified','version':'1','schedule':'disabled','verses':31}
    except Exception as error:
        print('Stopped',phase,type(error).__name__)
        return {'result':'stopped','phase':phase}
