"""Explicit disposable PostgreSQL 17 runner. Never accepts an environment DSN.

Each requested unittest target gets a fresh synthetic schema in the hardcoded
loopback database already used by frozen-provider tests. No provider requests.
Run from the repository root with the existing isolated Python environment.
"""
import os
from pathlib import Path
import subprocess
import sys
import psycopg

ROOT = Path(__file__).resolve().parents[3]
URL = 'postgresql://micha@127.0.0.1:55479/fca_agent_disposable'


def reset():
    with psycopg.connect(URL, autocommit=True) as conn:
        row = conn.execute("SELECT current_database(),current_setting('server_version_num'),current_setting('port')").fetchone()
        if not (conn.info.host == '127.0.0.1' and conn.info.port == 55479
                and row[0] == 'fca_agent_disposable' and 170000 <= int(row[1]) < 180000 and row[2] == '5432'):
            raise RuntimeError('Refusing non-disposable endpoint')
        conn.execute('DROP SCHEMA IF EXISTS public CASCADE')
        conn.execute('DROP SCHEMA IF EXISTS auth CASCADE')
        conn.execute('CREATE SCHEMA public')


if __name__ == '__main__':
    if not sys.argv[1:]: raise SystemExit('Specify unittest targets explicitly')
    env = dict(os.environ, DATABASE_URL=URL, GEMINI_API_KEY='synthetic-not-used',
               GEMINI_TEST_DATABASE_URL=URL,
               SMART_AGENT_ENABLED='false', FCA_AGENT_LOCAL_POSTGRES='1',
               PYTHONPATH=os.pathsep.join((str(ROOT/'backend'), str(ROOT/'backend/tests'))),
               PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    failed = False
    for target in sys.argv[1:]:
        if not target.startswith('test_agent_') or any(x not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.' for x in target):
            raise SystemExit('Only explicit agent unittest targets allowed')
        reset()
        if target=='test_agent_deletion.AgentDeletionTests':
            with psycopg.connect(URL,autocommit=True) as conn:
                if not conn.execute("SELECT 1 FROM pg_database WHERE datname='test_gemini'").fetchone():
                    conn.execute('CREATE DATABASE test_gemini')
            env['GEMINI_TEST_DATABASE_URL']=URL.replace('/fca_agent_disposable','/test_gemini')
        else:
            env['GEMINI_TEST_DATABASE_URL']=URL
        command=[sys.executable,'-B','-m','unittest',target,'-v']
        if target=='test_agent_postgres.AgentPostgresTests':
            command=[sys.executable,'-B','-c',
                     'import unittest; from test_agent_provider_regressions import fixture; '
                     'r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(fixture())); '
                     'raise SystemExit(not r.wasSuccessful())']
        result = subprocess.run(command, cwd=ROOT, env=env,
                                capture_output=True, text=True, encoding='utf-8')
        output = result.stdout + result.stderr
        (ROOT/'.git'/('semantic-' + target + '.log')).write_text(output, encoding='utf-8')
        lines = output.splitlines()
        print(target + ': ' + ' | '.join(x for x in lines if x.startswith(('Ran ', 'OK', 'FAILED'))), flush=True)
        if result.returncode:
            for i, line in enumerate(lines):
                if line.startswith(('FAIL:', 'ERROR:')):
                    print('\n'.join(lines[i:i+28]), flush=True)
        failed |= result.returncode != 0
    raise SystemExit(int(failed))
