from pathlib import Path
import json
import os
import shutil
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.request

fixture_dir = Path(__file__).resolve().parent
root = Path(sys.argv[1]).resolve(strict=True)
world = Path(sys.argv[2]).resolve(strict=True)
expected_source = sys.argv[3]
frontroot = root / 'frontend-nextjs'
if any(world.iterdir()):
    raise RuntimeError('The replay requires an empty scratch directory')
sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
if sha != expected_source:
    raise RuntimeError(f'Checkout mismatch: expected {expected_source}, got {sha}')
if shutil.disk_usage(world).free <= 11 * 2**30:
    raise RuntimeError('The replay requires more than 11 GiB free in scratch storage')

def port():
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0))
        return server.getsockname()[1]

bp, fp = port(), port()
back, front = f'http://127.0.0.1:{bp}', f'http://127.0.0.1:{fp}'
env = {key: os.environ[key] for key in ('HOME','PATH','TMPDIR','LANG') if key in os.environ}
env.update(dict(
    PYTHONPATH=str(root/'backend'), PYTHONDONTWRITEBYTECODE='1', PYTHON_DOTENV_DISABLED='1',
    DATABASE_URL='sqlite:///'+str(world/'world.db'), ENVIRONMENT='development',
    SECRET_KEY=secrets.token_hex(32), ATOM_PRODUCT_PROFILE='full',
    ATOM_DATA_DIR=str(world/'data'), ATOM_LANCEDB_PATH=str(world/'lance'),
    ATOM_OFFICE_DIR=str(world/'office'), PROJECT_SOURCE_ROOT=str(root), PROJECT_SOURCE_SHA=sha,
    PROJECT_BROWSER_WORLD=str(world), PROJECT_BROWSER_PASSWORD=secrets.token_hex(32),
    PROJECT_BACKEND_PORT=str(bp), PROJECT_FRONTEND=front, NEXT_PUBLIC_API_URL=back, BACKEND_URL=back,
    NEXTAUTH_URL=front, NEXTAUTH_SECRET=secrets.token_hex(32),
    NEXT_TELEMETRY_DISABLED='1', NODE_OPTIONS='--max-old-space-size=2048',
    NEXT_DIST_DIR='.next-invoice-proof', NODE_PATH=str(frontroot/'node_modules'),
))
sandbox = Path("/usr/bin/sandbox-exec")
if sys.platform != "darwin" or not os.access(sandbox, os.X_OK):
    raise RuntimeError("This replay requires macOS loopback isolation")
profile = "\n".join((
    "(version 1)",
    "(allow default)",
    "(deny network*)",
    f'(allow network-outbound (remote ip4 "localhost:{bp}"))',
    f'(allow network-outbound (remote ip4 "localhost:{fp}"))',
    "(allow network-inbound (local ip4))",
    "(allow network-inbound (local ip6))",
))
node = shutil.which('node')
if not node:
    raise RuntimeError('Node.js is required')
children = []
logs = []
nextenv = frontroot/'next-env.d.ts'
original_nextenv = nextenv.read_bytes()
def start(name, cmd, cwd):
    log = (world/(name+'.log')).open('w')
    logs.append(log)
    proc = subprocess.Popen([str(sandbox), "-p", profile, *cmd], cwd=cwd, env=env,
                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    children.append(proc)
    return proc

def ready(url, proc, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise RuntimeError(f'Process exited before readiness for {url}')
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.3)
    raise TimeoutError(f'Readiness expired for {url}')

try:
    backend = start('backend', [sys.executable, str(fixture_dir/'backend_worker.py'), 'initial'], root/'backend')
    ready(back+'/_source', backend, 45)
    web = start('frontend', [node, 'node_modules/next/dist/bin/next', 'dev', '--webpack',
                             '-H','127.0.0.1','-p',str(fp)], frontroot)
    ready(front+'/login', web, 100)
    browser = start('browser', [node, str(fixture_dir/'browser.cjs')], frontroot)
    (world/'live.json').write_text(json.dumps(dict(source=sha,pids=[proc.pid for proc in children])))
    deadline=time.monotonic()+210
    while browser.poll() is None:
        if shutil.disk_usage(world).free < 10 * 2**30:
            raise RuntimeError('Local free space fell below 10 GiB')
        if time.monotonic()>deadline:
            raise TimeoutError('Browser episode expired')
        time.sleep(0.5)
    if browser.returncode:
        raise RuntimeError(f'Browser exited with {browser.returncode}')
    subprocess.run([sys.executable, str(fixture_dir/'postflight.py'), str(world)], check=True)
    print((world/'browser-result.json').read_text(), flush=True)
finally:
    for proc in reversed(children):
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=8)
    for log in logs:
        log.close()
    if original_nextenv.replace(b'./.next/',b'./.next-invoice-proof/') == nextenv.read_bytes():
        nextenv.write_bytes(original_nextenv)
