import io, json, sys, unittest, hashlib,base64
from unittest.mock import Mock,patch
from build_deploy import source,out,root

class Releases(unittest.TestCase):
    def setUp(self):
        self.env=e={}
        with patch.dict(sys.modules,{'boto3':Mock()}):
            exec(source,e)
        self.lam=l=e['boto3'].client.return_value
        self.before=dict(FunctionVersion='1',RevisionId='r1')
        self.sha=hashlib.sha256(b'code').hexdigest()
        self.event=dict(mode='deploy',commit='a'*40,digest=self.sha)
        self.context=Mock()
        self.context.get_remaining_time_in_millis.return_value=300000
        e['inspect']=Mock(return_value=(self.before,e['SHA']))
        e['probe']=Mock()
        e['health']=Mock()
        e['time']=Mock()
        l.get_object.return_value=dict(ContentLength=4,Body=io.BytesIO(b'code'))
        cfg=dict(LastUpdateStatus='Successful',Environment=dict(Variables=dict(STAGE='staging')),Handler='app.handler',
                 Runtime='nodejs24.x',Version='2',CodeSha256=base64.b64encode(bytes.fromhex(self.sha)),State='Active')
        l.get_function_configuration.side_effect=[dict(cfg,RevisionId='latest',CodeSha256='AAAA'),cfg,cfg]
        l.update_function_code.return_value=cfg
        l.update_alias.return_value=l.get_alias.return_value=dict(RevisionId='r2')

    def release(self):
        return self.env['release'](self.event,self.context)['result']

    def test_switch(self):
        self.assertEqual(self.release(),'deployed')
        kw=self.lam.update_alias.call_args.kwargs
        self.assertEqual((kw['FunctionVersion'],kw['RevisionId'],kw['Name']),('2','r1','reviewed'))
        self.assertEqual(json.loads(kw['Description'])['prev'],['1',self.env['SHA']])
        self.assertEqual(len(self.env['probe'].call_args_list),2)

    def test_restore(self):
        self.env['health'].side_effect=[ValueError(),None]
        self.assertEqual(self.release(),'restored')
        self.assertEqual(self.lam.update_alias.call_args.kwargs['RevisionId'],'r2')
        self.assertEqual(self.lam.update_alias.call_args.kwargs['FunctionVersion'],'1')

    def test_candidate_failure(self):
        self.env['probe'].side_effect=[None,ValueError()]
        self.assertEqual(self.release(),'stopped')
        self.lam.update_alias.assert_not_called()

    def test_stale(self):
        self.env['inspect'].side_effect=[(self.before,'b'*64),({'RevisionId':'other'},'c'*64)]
        self.assertEqual(self.release(),'stopped')
        self.lam.update_alias.assert_not_called()

    def test_mismatch(self):
        self.event['digest']='0'*64
        self.assertEqual(self.release(),'stopped')
        self.lam.update_function_code.assert_not_called()

    def test_noop(self):
        self.env['inspect'].return_value=(self.before,self.sha)
        self.assertEqual(self.release(),'unchanged')
        self.lam.update_function_code.assert_not_called()

    def test_scope(self):
        self.assertEqual(out,json.loads((root/'deployment.json').read_text()))
        self.assertEqual([s['Action'] for s in out['Resources']['InvokeGrant']['Properties']['PolicyDocument']['Statement']],
                         ['lambda:InvokeFunction','s3:PutObject'])
        for text in ['production','iam:PassRole','UpdateFunctionConfiguration','EnableRule','DeleteFunction']:
            self.assertNotIn(text,json.dumps(out))
