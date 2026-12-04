import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
from tools.reconcile_ai_budget import validate, main, ReconciliationError


class ReconciliationUnitTests(unittest.TestCase):
    def decision(self):
        return dict(operation_id=str(uuid4()), environment='development',call_id=str(uuid4()),
            expected_reserved_nano=180160000,amount_nano=0,decision='verified_no_charge',
            reason='VERIFIED_PROVIDER_NO_CHARGE',operator='owner',evidence_type='provider_statement',
            evidence_ref='synthetic-receipt',evidence_sha256=hashlib.sha256(b'synthetic').hexdigest())

    def test_validation_no_floats_negative_or_private_free_text(self):
        for key,value in [('amount_nano',True),('amount_nano',0.1),('amount_nano',-1),
            ('amount_nano',2**63),('operator','private@example.com'),('evidence_ref','SECRET\nforged'),
            ('reason','HTTP_400'),('decision','cancelled'),('evidence_sha256','bad')]:
            with self.subTest(key=key,value=value),self.assertRaises(ReconciliationError):
                validate({**self.decision(),key:value})
        with self.assertRaises(ReconciliationError):validate({**self.decision(),'tokens':0})

    def invoke(self, *, execute=False, mismatch=False, env='development', failure=False):
        with tempfile.TemporaryDirectory() as folder:
            decision=Path(folder)/'decision.json';evidence=Path(folder)/'evidence.txt'
            decision.write_text(json.dumps(self.decision()),encoding='utf-8')
            evidence.write_bytes(b'wrong' if mismatch else b'synthetic')
            args=['--decision-file',str(decision),'--evidence-file',str(evidence)]
            if execute:args+=['--execute','--confirm','a'*64]
            with patch.dict(os.environ,{'FCA_ENVIRONMENT':env,'FCA_RECONCILIATION_DSN':'PRIVATE-DSN'},clear=True), \
                 patch('psycopg.connect') as connect, patch('tools.reconcile_ai_budget.reconcile',return_value={'outcome':'preview'}) as action, \
                 contextlib.redirect_stdout(io.StringIO()) as output,contextlib.redirect_stderr(io.StringIO()) as errors:
                if failure:connect.side_effect=RuntimeError('PRIVATE-DSN credentials')
                code=main(args)
                return code,connect,action,output.getvalue()+errors.getvalue()

    def test_preview_default_and_execute_explicit(self):
        for execute in (False,True):
            code,connect,action,output=self.invoke(execute=execute)
            self.assertEqual(code,0);connect.assert_called_once()
            self.assertEqual(action.call_args.kwargs['execute'],execute)
            self.assertNotIn('PRIVATE',output)

    def test_evidence_or_environment_mismatch_never_connects(self):
        for kwargs in ({'mismatch':True},{'env':'production'}):
            code,connect,action,output=self.invoke(**kwargs)
            self.assertEqual(code,1);connect.assert_not_called();action.assert_not_called()
            self.assertNotIn('PRIVATE',output)

    def test_database_errors_never_expose_secrets(self):
        code,connect,action,output=self.invoke(failure=True)
        self.assertEqual(code,1);action.assert_not_called()
        self.assertEqual(output.strip(),'{"error":"RECONCILIATION_FAILED"}')
