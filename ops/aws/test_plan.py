import unittest
import json
from contextlib import redirect_stdout
from io import StringIO
from plan import STACK, RULE, ROUTE, DIGEST, prepare, verify, attr, resource

ACCOUNT='123456789012'

def fixture():
    r={'HttpApi':resource('ApiGatewayV2::Api',Name='recovery',ProtocolType='HTTP'),
       'ServerlessDeploymentBucket':resource('S3::Bucket'),
       RULE:resource('Events::Rule',ScheduleExpression='rate(1 minute)',State='ENABLED',
                     Targets=[dict(Id='Cron',Arn=attr('CronsLambdaFunction'))]),
       ROUTE:resource('ApiGatewayV2::Integration',ApiId={'Ref':'HttpApi'},IntegrationType='AWS_PROXY',
                      IntegrationUri=attr('ApiLambdaFunction'),PayloadFormatVersion='2.0')}
    outputs={}
    for n,handler,perm in [('Api','app.handler','ApiLambdaPermissionHttpApi'),
                           ('Crons','crons.handler','CronsLambdaPermissionEventsRuleSchedule1')]:
        key=n+'LambdaFunction'
        r[key]=resource('Lambda::Function',Handler=handler,FunctionName=STACK+'-'+n.lower(),
                        Role='arn:aws:iam::'+ACCOUNT+':role/bibletags-data',Code={},MemorySize=1024,
                        Timeout=29,Runtime='nodejs20.x',Environment={'Variables':dict(
                            STAGE='staging',RDS_PASSWORD='dummy',RDS_USERNAME='test',
                            AWS_SECRET_ACCESS_KEY_OVERRIDE='never-copy',AWS_ACCESS_KEY_ID_OVERRIDE='never-copy')})
        r[perm]=resource('Lambda::Permission')
        r[n+'LambdaVersionOld']=resource('Lambda::Version')
        outputs[key+'QualifiedArn']={'Value':{'Ref':n+'LambdaVersionOld'}}
    return dict(Resources=r,Outputs=outputs)

class Plan(unittest.TestCase):
    def test_scope(self):
        old=fixture()
        new=prepare(old,ACCOUNT,'pinned')
        self.assertEqual(fixture(),old)
        self.assertNotIn('never-copy',json.dumps(new))
        self.assertEqual(new['Resources'][RULE]['Properties']['State'],'DISABLED')
        self.assertEqual(new['Resources'][ROUTE]['Properties']['IntegrationUri'],{'Ref':'RecoveryApiAlias'})
        for n in ('Api','Crons'):
            p=new['Resources']['Recovery'+n+'Function']['Properties']
            self.assertEqual(p['Code']['S3ObjectVersion'],'pinned')
            self.assertEqual(p['Runtime'],'nodejs24.x')
            self.assertEqual(p['Environment']['Variables']['STAGE'],'staging')
            self.assertEqual(p['FunctionName'],STACK+'-'+n.lower()+'-v2')
            self.assertEqual(new['Resources']['Recovery'+n+'Alias']['Properties']['FunctionVersion'],
                             attr('Recovery'+n+'Version'+DIGEST,'Version'))
    def test_guard(self):
        for field,bad in [('FunctionName','production'),('Role','unknown'),('Handler','unexpected')]:
            old=fixture()
            old['Resources']['ApiLambdaFunction']['Properties'][field]=bad
            with self.assertRaises(SystemExit):
                prepare(old,ACCOUNT)
        old=fixture()
        old['Resources']['CronsLambdaFunction']['Properties']['Environment']['Variables']['STAGE']='production'
        with self.assertRaises(SystemExit):
            prepare(old,ACCOUNT)
    def test_changes(self):
        old=fixture()
        new=prepare(old,ACCOUNT)
        a,b=old['Resources'],new['Resources']
        changes=[dict(ResourceChange=dict(LogicalResourceId=k,ResourceType=(a.get(k) or b[k])['Type'],
                 Action='Add' if k not in a else 'Remove' if k not in b else 'Modify',Replacement='False'))
                 for k in a.keys()|b.keys() if a.get(k)!=b.get(k)]
        self.assertEqual(len(changes),20)
        with redirect_stdout(StringIO()):
            verify(old,new,changes)
            for c in changes:
                c['ResourceChange']['Replacement']='True'
            with self.assertRaises(SystemExit):
                verify(old,new,changes)
            with self.assertRaises(SystemExit):
                verify(old,new,changes[:-1])

class WrapperTests(unittest.TestCase):
    @staticmethod
    def archive(wrapper, target):
        from io import BytesIO
        from zipfile import ZipFile
        out=BytesIO()
        with ZipFile(out,'w') as z:
            z.writestr(target+'.js','')
            z.writestr(wrapper+'.js',f"const userHandler = require('./{target}.js');\n"
                       "module.exports.handler = serverlessSDK.handler(userHandler.handler, handlerWrapperArgs);")
        return out.getvalue()

    def test_known_entries(self):
        from plan import original_handler
        for name,entry in [('Api','app'),('Crons','crons')]:
            wrapper='s_'+name.lower()
            direct=entry+'.handler'
            self.assertEqual(original_handler(name,direct,b''),direct)
            self.assertEqual(original_handler(name,wrapper+'.handler',self.archive(wrapper,entry)),direct)

    def test_reject_unknown_and_crossed_handlers(self):
        from plan import original_handler
        for configured in ['s_crons.handler','other.handler','s_api.handler']:
            with self.assertRaises(SystemExit):
                original_handler('Api',configured,self.archive('s_api','crons'))
