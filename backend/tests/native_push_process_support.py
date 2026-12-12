"""Local subprocess fixtures; no provider calls or credentials."""
import asyncio
import sys
from native_push_process import Supervisor


def command(body='return 0'):
    return [sys.executable, '-B', '-c',
            'from native_push_process import serve\ndef run(pool):\n' +
            '\n'.join('    ' + line for line in body.splitlines()) +
            '\nraise SystemExit(serve(run))\n']


async def one_pass(body, seconds=5):
    supervisor = Supervisor(command(body), seconds=seconds)
    try:
        return await supervisor.run(asyncio.Event())
    finally:
        await supervisor.close()
