import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

repo = Path(sys.argv[1])
backend_repo = Path(sys.argv[2])
world = Path(__file__).resolve().parent
def allocate_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]
backend_port, front_port, unused_port = [allocate_port() for _ in range(3)]
assert len({backend_port,front_port,unused_port}) == 3
backend = f'http://127.0.0.1:{backend_port}'
frontend = f'http://127.0.0.1:{front_port}'
public = f'http://localhost:{unused_port}'
policy = world/'local.sb'
policy.write_text('(version 1)\n(allow default)\n(deny network*)\n'
                  f'(allow network-outbound (remote ip4 "localhost:{backend_port}"))\n'
                  '(allow network-inbound (local ip4))\n(allow network-inbound (local ip6))\n')
env = {'PATH':os.environ['PATH'],'HOME':str(world),'TMPDIR':str(world),
       'BACKEND_URL':backend,'NEXT_PUBLIC_API_URL':public,'NEXT_PUBLIC_ALLOW_LOOPBACK':'1',
       'NEXT_DIST_DIR':'.next-dual-app-forwarding-smoke','NEXT_TELEMETRY_DISABLED':'1',
       'PYTHONPATH':str(backend_repo/'backend'),'NODE_ENV':'development'}
processes = []
def start(name, args, cwd):
    with (world/f'{name}.log').open('w') as log:
        process = subprocess.Popen(['/usr/bin/sandbox-exec','-f',str(policy),*args],
                                   cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,
                                   start_new_session=True)
    processes.append(process)
    return process
def wait_for(url, process):
    for _ in range(70):
        assert process.poll() is None, f'local service exited: {process.returncode}'
        try:
            with urlopen(url, timeout=2) as response:
                return json.load(response)
        except OSError:
            time.sleep(.5)
    raise RuntimeError('local startup deadline')
try:
    backend_process = start('backend',[sys.executable,'-c',
        'from fastapi import FastAPI; from api.product_profile_routes import router; '
        'import uvicorn,sys; app=FastAPI(); app.include_router(router); '
        'uvicorn.run(app,host="127.0.0.1",port=int(sys.argv[1]))',str(backend_port)],world)
    front_process = start('frontend',['node','node_modules/next/dist/bin/next','dev','--webpack',
                                     '-H','127.0.0.1','-p',str(front_port)],repo/'frontend-nextjs')
    expected = wait_for(backend+'/api/product/profile',backend_process)
    observed = wait_for(frontend+'/api/product/profile',front_process)
    assert observed == expected
    proof = {'comparison':'direct and proxied product-profile bodies match',
             'public_and_internal_origins_distinct':True,'local_http':True}
    (world/'proof.json').write_text(json.dumps(proof,indent=2)+'\n')
    print(json.dumps(proof))
finally:
    for process in processes:
        if process.poll() is None:
            os.killpg(process.pid,signal.SIGTERM)
    for process in processes:
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL)
            process.wait()
