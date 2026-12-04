"""Reset only the hardcoded disposable local database after endpoint verification."""
import psycopg
DSN='dbname=fca_agent_disposable host=/tmp/fca-agent-pg-cluster/socket port=55479 user=micha'
with psycopg.connect(DSN,autocommit=True) as conn:
    assert conn.info.host=='/tmp/fca-agent-pg-cluster/socket'
    assert conn.execute("SELECT current_database(),inet_server_addr(),current_setting('port')").fetchone()==('fca_agent_disposable',None,'55479')
    conn.execute('DROP SCHEMA IF EXISTS public CASCADE')
    conn.execute('DROP SCHEMA IF EXISTS auth CASCADE')
    conn.execute('CREATE SCHEMA public')
    print('Verified disposable Unix-socket database reset; no network listener.')
