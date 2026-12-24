"""Render a fixed read-only staging rehearsal stack."""
import json
from pathlib import Path
root=Path(__file__).resolve().parent
code=(root/'rehearse.py').read_text()
compile(code,'index.py','exec')
ns={}
exec(code.split('def check')[0].replace('import boto3',''),ns)
a=ns['ACCOUNT']
fn=ns['ARN']
def allow(action,resource):
    return dict(Effect='Allow',Action=action,Resource=resource)
def resource(kind,**props):
    return dict(Type='AWS::'+kind,Properties=props)
def attr(key):
    return {'Fn::GetAtt':[key,'Arn']}
def policy(rules):
    return dict(PolicyName='BibleTagsStagingRehearsal',PolicyDocument=dict(Version='2012-10-17',Statement=rules))
rules=[
    allow(['logs:CreateLogStream','logs:PutLogEvents'],attr('Audit')),
    allow(['cloudformation:DescribeStacks','cloudformation:ListStackResources'],f'arn:aws:cloudformation:us-east-1:{a}:stack/bibletags-data-staging/*'),
    allow('events:DescribeRule',f'arn:aws:events:us-east-1:{a}:rule/'+ns['RULE']),
    allow('apigateway:GET','arn:aws:apigateway:us-east-1::/apis/z2pjb7a9jj/integrations/35n8x3b'),
    allow('lambda:GetAlias',fn),
    allow('lambda:InvokeFunction',fn+':1'),
    allow('s3:GetObject','arn:aws:s3:::'+ns['BUCKET']+'/'+ns['KEY'])]
resources=dict(
    Audit=resource('Logs::LogGroup',RetentionInDays=14),
    Runner=resource('IAM::Role',AssumeRolePolicyDocument=dict(Version='2012-10-17',Statement=[
        dict(Effect='Allow',Principal={'Service':'lambda.amazonaws.com'},Action='sts:AssumeRole')]),Policies=[policy(rules)]),
    Controller=resource('Lambda::Function',FunctionName='BibleTagsStagingReleaseController',Runtime='python3.13',
        Handler='index.handler',Timeout=120,MemorySize=256,LoggingConfig=dict(LogGroup={'Ref':'Audit'}),
        Role=attr('Runner'),Code=dict(ZipFile=code)),
    InvokeGrant=resource('IAM::RolePolicy',RoleName='StudyGitHub-bibletags-data-staging',
                         **policy([allow('lambda:InvokeFunction',attr('Controller'))])))
template=dict(AWSTemplateFormatVersion='2010-09-09',Description='BibleTags staging release controller - rehearsal only',Resources=resources)
if __name__=='__main__':
    (root/'rehearsal.json').write_text(json.dumps(template,indent=2)+'\n')
