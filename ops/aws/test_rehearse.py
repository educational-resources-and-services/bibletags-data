import io,json,sys,unittest
from unittest.mock import Mock,patch
from build_rehearsal import template,root,code

class TestRehearsal(unittest.TestCase):
    def setUp(self):
        self.env=e={}
        with patch.dict(sys.modules,{'boto3':Mock()}):
            exec(code,e)
        self.aws=c=e['boto3'].client.return_value
        self.event=dict(mode='check',digest=e['SHA'])
        c.describe_stacks.return_value=dict(Stacks=[dict(StackStatus='UPDATE_COMPLETE')])
        ids=dict(HttpApi='z2pjb7a9jj',HttpApiIntegrationApi='35n8x3b',ServerlessDeploymentBucket=e['BUCKET'],
                 CronsEventsRuleSchedule1=e['RULE'])
        ids['RecoveryApiVersion'+e['SHA']]=e['ARN']+':1'
        c.list_stack_resources.return_value=dict(StackResourceSummaries=[dict(LogicalResourceId=k,PhysicalResourceId=v) for k,v in ids.items()])
        c.describe_rule.return_value=dict(State='DISABLED')
        c.get_integration.return_value=dict(IntegrationUri=e['ARN']+':reviewed')
        c.get_alias.return_value=dict(FunctionVersion='1',RevisionId='abc')
        c.get_object.return_value=dict(ContentLength=1,Body=Mock())
        c.get_object.return_value['Body'].iter_chunks.return_value=[b'x']
        rows=[dict(id=f'01001{i:03}-lxx') for i in range(1,32)]
        payload=dict(statusCode=200,body=json.dumps(dict(data=dict(chapter=rows))))
        c.invoke.return_value=dict(ExecutedVersion='1',Payload=io.BytesIO(json.dumps(payload).encode()))

    def run_check(self):
        with patch.object(self.env['hashlib'],'sha256') as h:
            h.return_value.hexdigest.return_value=self.env['SHA']
            return self.env['handler'](self.event,None)

    def test_success(self):
        self.assertEqual(self.run_check()['result'],'verified')
        self.assertEqual(self.aws.invoke.call_args.kwargs['Qualifier'],'1')

    def test_reject_deploy(self):
        self.event['mode']='deploy'
        self.assertEqual(self.run_check()['phase'],'input')
        self.aws.invoke.assert_not_called()

    def test_archive_mismatch(self):
        self.assertEqual(self.env['handler'](self.event,None)['phase'],'archive')
        self.aws.invoke.assert_not_called()

    def test_schedule(self):
        self.aws.describe_rule.return_value=dict(State='ENABLED')
        self.assertEqual(self.run_check()['phase'],'schedule')
        self.aws.invoke.assert_not_called()

    def test_wrong_version(self):
        self.aws.invoke.return_value['ExecutedVersion']='2'
        self.assertEqual(self.run_check()['phase'],'probe')

    def test_policy(self):
        self.assertEqual(template,json.loads((root/'rehearsal.json').read_text()))
        self.assertNotIn('production',json.dumps(template))
        for op in ['UpdateAlias','UpdateFunctionCode','PublishVersion','EnableRule','PutObject','PassRole']:
            self.assertNotIn(':'+op,json.dumps(template))
