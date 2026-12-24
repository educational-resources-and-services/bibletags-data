import base64
import hashlib
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock
from preflight import inspect, STACK

class Missing(Exception):
    pass

class Check(unittest.TestCase):
    def setUp(self):
        self.aws = a = Mock()
        account = '123456789012'
        a.get_caller_identity.return_value = {'Account':account}
        a.describe_stacks.return_value = {'Stacks':[{'StackStatus':'UPDATE_ROLLBACK_COMPLETE'}]}
        a.describe_rule.return_value = {'State':'DISABLED'}
        prefix = f'arn:aws:lambda:us-east-1:{account}:function:{STACK}-'
        a.list_targets_by_rule.return_value = {'Targets':[{'Arn':prefix+'crons'}]}
        a.get_integration.return_value = {'IntegrationUri':prefix+'api'}
        a.exceptions.ResourceNotFoundException = Missing
        a.get_function_configuration.side_effect = Missing
        a.get_object.return_value = {'Body':Mock(iter_chunks=lambda size:[b'old'])}
        inventory = dict(HttpApi='api', HttpApiIntegrationApi='integration',
                         CronsEventsRuleSchedule1=STACK+'-schedule',
                         ServerlessDeploymentBucket=STACK+'-serverlessdeploymentbucket-test')
        r, outputs = {}, {}
        for n in ['Api','Crons']:
            key = n+'LambdaFunction'
            inventory[key] = STACK+'-'+n.lower()
            r[key] = {'Properties':dict(FunctionName=inventory[key],
                Environment={'Variables':{'STAGE':'staging','RDS_PASSWORD':'secret-value'}},
                Code={'S3Bucket':{'Ref':'ServerlessDeploymentBucket'},
                      'S3Key':'serverless/bibletags-data/staging/old.zip'})}
            r[n+'Version'] = {'Properties':{'CodeSha256':base64.b64encode(hashlib.sha256(b'old').digest()).decode()}}
            outputs[key+'QualifiedArn'] = {'Value':{'Ref':n+'Version'}}
        a.list_stack_resources.return_value = {'StackResourceSummaries':[
            dict(LogicalResourceId=k,PhysicalResourceId=v) for k,v in inventory.items()]}
        a.get_template.return_value = {'TemplateBody':dict(Resources=r,Outputs=outputs)}
        self.run_check = lambda: inspect(lambda service:a, account)

    def test_inventory(self):
        with redirect_stdout(io.StringIO()) as out:
            self.run_check()
        self.assertNotIn('secret-value',out.getvalue())
        self.assertEqual(out.getvalue().count('archive matches version True'),2)
        self.aws.get_object.assert_called_once()

    def test_enabled(self):
        self.aws.describe_rule.return_value['State']='ENABLED'
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(SystemExit,'schedule'):
            self.run_check()

    def test_existing(self):
        self.aws.get_function_configuration.side_effect=None
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(SystemExit,'already exists'):
            self.run_check()

    def test_wrong_account(self):
        with self.assertRaisesRegex(SystemExit,'account'):
            inspect(lambda service:self.aws,'999999999999')
        self.aws.describe_stacks.assert_not_called()
