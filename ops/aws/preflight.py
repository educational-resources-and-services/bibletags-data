"""Read-only recovery inventory. Never log templates, policies, credentials or URLs."""
import base64
import hashlib
import json
import sys

STACK = 'bibletags-data-staging'
REGION = 'us-east-1'


def check(value, message):
    if not value:
        raise SystemExit('STOP: ' + message)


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
            digest = hashlib.sha256()
            for chunk in stream.iter_chunks(1024*1024):
                digest.update(chunk)
            hashes[obj] = base64.b64encode(digest.digest()).decode()
        version = template['Outputs'][key+'QualifiedArn']['Value']['Ref']
        v = resources[version]
        print(name,'version retained',v.get('DeletionPolicy')=='Retain',
              'archive matches version',v['Properties'].get('CodeSha256')==hashes[obj])
    print('Read-only inventory finished')


if __name__ == '__main__':
    import boto3
    try:
        inspect(lambda name: boto3.client(name, region_name=REGION), sys.argv[1])
    except Exception as error:
        print('STOP',type(error).__name__,getattr(error,'operation_name',''),
              (getattr(error,'response',None) or {}).get('Error',{}).get('Code',''))
        sys.exit(1)
