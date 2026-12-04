#!/usr/bin/env bash
set -euo pipefail
root=/tmp/fca-agent-pg-cluster
# Never reuse or delete an unknown directory.
test ! -e "$root"
mkdir -m 700 "$root"
/usr/lib/postgresql/16/bin/initdb -D "$root/data" --auth=trust > "$root/init.log"
mkdir -m 700 "$root/socket"
/usr/lib/postgresql/16/bin/pg_ctl -D "$root/data" -l "$root/server.log" -o "-h '' -k $root/socket -p 55479" start
/usr/lib/postgresql/16/bin/createdb -h "$root/socket" -p 55479 fca_agent_disposable
/usr/lib/postgresql/16/bin/psql -h "$root/socket" -p 55479 -d fca_agent_disposable -Atc "SELECT current_database(),inet_server_addr(),current_setting('port');"
