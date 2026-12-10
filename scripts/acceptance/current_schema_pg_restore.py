"""Hosted-only current-schema logical restore; parent imports stdlib only.

Uses the existing fresh initializer and canonical main_api_app/auth/routes.
Never accepts a user URL, container or database name. Does not run locally.
Raw logs/dump stay private on the disposable runner; upload only proof JSON.
"""
import hashlib
import io
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from urllib.parse import quote, urlencode
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
SOURCE, TARGET = 'atom_restore_source', 'atom_restore_target'
STAGE = 'preflight'
CHILD_GUARD = "import os; assert os.environ.get('ATOM_RESTORE_GUARD_ACTIVE') == 'loopback-python-v1', 'Loopback guard did not load'; "


def require(value, label):
    if not value:
        raise RuntimeError(label)



def office_fixture():
    """Build a self-contained, deterministic-content DOCX using only stdlib."""
    fixture = io.BytesIO()
    with ZipFile(fixture, 'w') as doc:
        doc.writestr('[Content_Types].xml', """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>""")
        doc.writestr('_rels/.rels', """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>""")
        doc.writestr('word/document.xml', """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body><w:p><w:r><w:t>Restored office fixture</w:t></w:r></w:p></w:body>
</w:document>""")
    return fixture.getvalue()


def command_failure_summary(tool, returncode, stderr):
    """Emit only fixed diagnostic labels; never command text, SQL, values or stderr."""
    text = stderr.decode('utf-8', errors='replace').lower()
    signatures = {
        'foreign_key_violation': 'violates foreign key constraint',
        'duplicate_object': 'already exists',
        'missing_object': 'does not exist',
        'permission_denied': 'permission denied',
        'invalid_archive': 'not a valid archive',
        'unsupported_archive': 'unsupported version',
        'unexpected_eof': 'end of file',
        'connection_failure': 'connection to server',
        'memory_limit': 'out of memory',
        'shared_memory_limit': 'could not resize shared memory segment',
        'disk_limit': 'no space left on device',
        'invalid_input': 'invalid input syntax',
        'check_violation': 'violates check constraint',
        'not_null_violation': 'violates not-null constraint',
        'lock_limit': 'max_locks_per_transaction',
    }
    return {'tool': tool if tool in {'psql','pg_dump','pg_restore','createdb','pg_basebackup','pg_verifybackup','pg_ctl'} else 'other',
        'returncode': returncode, 'stderr_bytes': len(stderr),
        'categories': sorted(key for key, phrase in signatures.items() if phrase in text)}



def catalog_fingerprints(rows):
    """Retain object identity/typed catalog attributes, never raw definitions."""
    result = [{"object_key": row["object_key"], "attributes": row["attributes"],
        "definition_sha256": hashlib.sha256(json.dumps(row["definition"],
            ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()}
        for row in rows]
    return sorted(result, key=lambda row: (json.dumps(row["object_key"]), row["definition_sha256"]))



def stable_check_definition(definition, reparse, limit=4):
    """Ask PostgreSQL for a bounded fixed point; never discard a CHECK."""
    current = definition
    seen = {current}
    for round_number in range(1, limit + 1):
        rebuilt = reparse(current)
        require(isinstance(rebuilt, str) and rebuilt.startswith("CHECK "),
            "Malformed reconstructed CHECK")
        if rebuilt == current:
            return current, round_number
        require(rebuilt not in seen, "CHECK reconstruction cycled")
        seen.add(rebuilt)
        current = rebuilt
    raise RuntimeError("CHECK reconstruction did not stabilize")


def main():
    global STAGE
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'Hosted GitHub runner required')
    require(os.environ.get('GITHUB_REPOSITORY') == 'rush86999/atom', 'Repository identity mismatch')
    runner = Path(os.environ['RUNNER_TEMP']).resolve()
    out = runner / 'current-schema-restore-proof'
    world = runner / 'current-schema-restore-private'
    require(not out.exists() and not world.exists(), 'Fresh qualification paths required')
    out.mkdir(); world.mkdir()
    office_probe = os.environ.get('ATOM_RESTORE_OFFICE_FILE_PROBE') == '1'
    vector_probe = os.environ.get('ATOM_RESTORE_VECTOR_PROBE') == '1'
    concurrent_probe = os.environ.get('ATOM_RESTORE_CONCURRENT_PROBE') == '1'
    require(not (office_probe and vector_probe), 'Run storage qualifications separately')
    executed_source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    require(executed_source == os.environ['GITHUB_SHA'], 'Workflow/source identity mismatch')
    report = {'phase': 'incomplete', 'source_prefix': executed_source[:12],
        'scope': 'Current-source single-database logical SQL recovery and canonical authenticated API readback in controlled test mode',
        'app_complete': False, 'public_readbacks': [], 'process_pids': []}
    pitr = os.environ.get('ATOM_RESTORE_PITR_PROBE') == '1'
    failback = os.environ.get('ATOM_RESTORE_FAILBACK_PROBE') == '1'
    promotion = failback or os.environ.get('ATOM_RESTORE_PROMOTION_PROBE') == '1'
    reconnect = failback or os.environ.get('ATOM_RESTORE_RECONNECT_PROBE') == '1'
    require(not reconnect or promotion, 'Live reconnection requires standby promotion')
    database_endpoint = None
    endpoint_thread = None
    require(not promotion or not (pitr or office_probe or vector_probe),
            'Run standby promotion separately')
    require(not concurrent_probe or not (pitr or promotion or office_probe or vector_probe),
            'Run concurrent writes separately')
    container = None
    host_port = None
    run_id, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    require(bool(re.fullmatch(r'[0-9]+', run_id)) and bool(re.fullmatch(r'[0-9]+', attempt)), 'Run identity required')
    owned_name = 'atom-pg-restore-' + run_id + '-' + attempt
    database_password = secrets.token_urlsafe(36)
    pg_env = dict(os.environ, PGPASSWORD=database_password)
    app = None
    logs = []
    def pg(tool, args, *, data=None, output=None):
        command = ['docker', 'exec'] + (['-i'] if data is not None else []) + [
            '--env', 'PGPASSWORD', container, tool, *args]
        result = subprocess.run(command, input=data, stdout=output or subprocess.PIPE,
            stderr=subprocess.PIPE, env=pg_env, timeout=180)
        if result.returncode:
            report['command_failure'] = command_failure_summary(tool, result.returncode, result.stderr)
        require(result.returncode == 0, 'PostgreSQL command refused at ' + STAGE)
        return result.stdout
    def sql(database, statement):
        return pg('psql', ['-X', '-A', '-t', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', database],
            data=statement.encode()).decode()
    def identity(database):
        row = json.loads(sql(database, "SELECT json_build_object('database',current_database(),'user',current_user,'schema',current_schema(),'version',current_setting('server_version'),'cluster',(SELECT system_identifier::text FROM pg_control_system()),'encoding',pg_encoding_to_char(encoding),'collation',datcollate,'ctype',datctype,'locale_provider',datlocprovider) FROM pg_database WHERE datname=current_database();"))
        require((row['database'], row['user'], row['schema']) == (database, 'postgres', 'public'), 'Database identity mismatch')
        require(row['version'].startswith('15.'), 'Expected PostgreSQL15')
        return row
    catalog_debug = {}
    def canonical_check(database, table, definition):
        quoted = '"' + table.replace('"', '""') + '"'
        relation_literal = ('public.' + quoted).replace("'", "''")
        clone_types = (
            "(SELECT jsonb_agg(jsonb_build_array(attname,atttypid,atttypmod,attcollation) ORDER BY attname) "
            "FROM pg_attribute WHERE attrelid='" + relation_literal + "'::regclass "
            "AND attnum>0 AND NOT attisdropped) = "
            "(SELECT jsonb_agg(jsonb_build_array(attname,atttypid,atttypmod,attcollation) ORDER BY attname) "
            "FROM pg_attribute WHERE attrelid='pg_temp.atom_restore_check_parse'::regclass "
            "AND attnum>0 AND NOT attisdropped)")
        def reparse(value):
            # The table and definition come only from this owned fresh catalog.
            # LIKE copies types/collations; empty temporary DDL rolls back.
            statement = (
                'BEGIN; CREATE TEMP TABLE atom_restore_check_parse '
                '(LIKE public.' + quoted + ' EXCLUDING CONSTRAINTS EXCLUDING INDEXES EXCLUDING DEFAULTS); '
                'ALTER TABLE pg_temp.atom_restore_check_parse ADD CONSTRAINT atom_restore_check_probe '
                 + value + "; SELECT json_build_object('definition',pg_get_constraintdef(oid),'typed_clone_verified',(" + clone_types + ")) "
                "FROM pg_constraint WHERE conrelid='pg_temp.atom_restore_check_parse'::regclass "
                "AND conname='atom_restore_check_probe'; ROLLBACK;")
            result = pg('psql', ['-X','-q','-A','-t','-v','ON_ERROR_STOP=1','-U','postgres','-d',database],data=statement.encode())
            row = json.loads(result.decode())
            require(row['typed_clone_verified'] is True, 'Temporary CHECK parser column types/collations differ')
            return row['definition']
        return stable_check_definition(definition, reparse)
    def status_check_truth(database):
        expression = sql(database, "SELECT pg_get_expr(k.conbin,k.conrelid) FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname='canvas_grade_runs' AND k.conname='ck_canvas_grade_runs_status';").strip()
        require(bool(expression), 'Current grading status CHECK missing')
        allowed = ['pending','running','completed','failed','interrupted']
        values = allowed + ['invalid','PENDING','pending ',' pending','pending\n','',None]
        payload = json.dumps(values).replace("'", "''")
        result = json.loads(sql(database, "SELECT json_agg(json_build_object('status',status,'verdict',(" + expression + ")) ORDER BY ordinal) FROM (SELECT value::varchar AS status,ordinality AS ordinal FROM jsonb_array_elements_text('" + payload + "'::jsonb) WITH ORDINALITY AS input(value,ordinality)) AS sample;"))
        require([row['verdict'] for row in result] == [None if value is None else value in allowed for value in values], 'Status CHECK behavior changed')
        return result
    def snapshot(database):
        names = sql(database, "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename;").splitlines()
        tables = {}
        for name in names:
            quoted = '"' + name.replace('"', '""') + '"'
            rows = sql(database, 'SELECT row_to_json(t)::text FROM public.' + quoted + ' AS t ORDER BY row_to_json(t)::text;')
            tables[name] = {'rows': len(rows.splitlines()), 'sha256': hashlib.sha256(rows.encode()).hexdigest()}
        structure = sql(database, "SELECT c.relname,a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,a.attgenerated,coalesce(pg_get_expr(d.adbin,d.adrelid),'') FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum;")
        indexes = sql(database, "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY tablename,indexname;")
        constraints = sql(database, "SELECT c.relname,k.conname,pg_get_constraintdef(k.oid) FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' ORDER BY c.relname,k.conname;")
        sequences = sql(database, "SELECT sequencename,data_type,start_value,min_value,max_value,increment_by,cycle,cache_size,last_value FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename;")
        # PostgreSQL deparse is not original SQL. Reparse CHECKs with their
        # actual column types to a fixed point; all other text stays exact.
        def objects(query):
            rows = sql(database, query).splitlines()
            return catalog_fingerprints([json.loads(row) for row in rows])
        columns = objects("SELECT json_build_object('object_key',json_build_array(c.relname,a.attname),'attributes',json_build_object('type',format_type(a.atttypid,a.atttypmod),'not_null',a.attnotnull,'generated',a.attgenerated),'definition',pg_get_expr(d.adbin,d.adrelid)) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped;")
        index_objects = objects("SELECT json_build_object('object_key',json_build_array(tablename,indexname),'attributes',json_build_object(),'definition',indexdef) FROM pg_indexes WHERE schemaname='public';")
        constraint_rows = [json.loads(row) for row in sql(database, "SELECT json_build_object('object_key',json_build_array(c.relname,k.conname),'attributes',json_build_object('type',k.contype,'validated',k.convalidated,'deferrable',k.condeferrable,'deferred',k.condeferred),'definition',pg_get_constraintdef(k.oid)) FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' ORDER BY c.relname,k.conname;").splitlines()]
        def constraint_text(rows):
            return ''.join('|'.join([*row['object_key'],row['definition']])+'\n' for row in rows)
        require(constraint_text(constraint_rows) == constraints, 'Catalog row reconstruction mismatch')
        raw_hash = hashlib.sha256((structure+indexes+constraints).encode()).hexdigest()
        normalized = []
        for row in constraint_rows:
            if row['attributes']['type'] != 'c':
                continue
            original = row['definition']
            canonical, rounds = canonical_check(database,row['object_key'][0],original)
            normalized.append({'object_key':row['object_key'],'parse_rounds':rounds,
                'changed_rendering':original!=canonical,
                'raw_definition_sha256':hashlib.sha256(json.dumps(original,separators=(',',':')).encode()).hexdigest(),
                'canonical_definition_sha256':hashlib.sha256(json.dumps(canonical,separators=(',',':')).encode()).hexdigest()})
            row['definition'] = canonical
        constraints = constraint_text(constraint_rows)
        constraint_objects = catalog_fingerprints(constraint_rows)
        catalog_debug[database] = {'raw_schema_catalog_sha256':raw_hash,'check_reconstructions':normalized}

        heads = sql(database, 'SELECT version_num FROM public.alembic_version ORDER BY version_num;').splitlines()
        return {'schema_catalog_comparison': 'postgresql15_check_reparse_v1', 'tables': tables, 'heads': heads, 'schema_catalog_sha256': hashlib.sha256((structure+indexes+constraints).encode()).hexdigest(),
                'sequence_state_sha256': hashlib.sha256(sequences.encode()).hexdigest(),
                'catalog_objects': {'columns': columns, 'indexes': index_objects, 'constraints': constraint_objects}}
    secret = secrets.token_urlsafe(48)
    password = 'Restore-' + secrets.token_hex(16) + '!9'
    email = 'restore-qualification@example.com'
    def environment(database):
        home = world / 'home'; home.mkdir(exist_ok=True)
        env = {'PATH': os.environ['PATH'], 'HOME': str(home), 'LANG': 'C.UTF-8',
            'PYTHONUNBUFFERED': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
            # Explicit owned PostgreSQL URL: TESTING=1 would force SQLite.
            'DATABASE_URL': 'postgresql+psycopg2://postgres:' + quote(database_password, safe='') + '@127.0.0.1:' + str(host_port) + '/' + database,
            'ENVIRONMENT': 'test', 'SECRET_KEY': secret, 'ATOM_DEPLOYMENT_AUDIENCE': 'development',
            'ATOM_PRODUCT_PROFILE': 'core', 'ATOM_LOCAL_ONLY': 'true',
            'PYTHONPATH': str(ROOT/'scripts/acceptance/hosted_restore_guard')+os.pathsep+str(ROOT/'backend'),
            'ATOM_RESTORE_GUARD_FILE': str(world/'blocked-network.jsonl'),
            'ATOM_DATA_DIR': str(world/'data'), 'ATOM_OFFICE_DIR': str(world/'office'),
            'ATOM_OUTPUT_DIR': str(world/'output'), 'ATOM_EMAIL_ATTACHMENT_DIR': str(world/'attachments'),
            'ATOM_LANCEDB_PATH': str(world/'lance'), 'LANCEDB_URI': str(world/'lance'), 'LANCEDB_URI_BASE': str(world/'lance'),
            'BYOK_CONFIG_FILE': str(world/'byok-config.json'), 'BYOK_KEYS_FILE': str(world/'byok-keys.json'),
            'BYOK_ENC_KEY_FILE': str(world/'byok-encryption-key'), 'EMBEDDING_REGISTRY_FILE': str(world/'embeddings.json'),
            'ATOM_PAIR_MEMO_PATH': str(world/'pair-memos.json'), 'ATOM_BPE_DATA_DIR': str(world/'bpe'),
            'ATOM_BOOTSTRAP_PASSWORD_FILE': str(world/'bootstrap-password'),
            'LOG_FILE': str(world/'app.log'), 'AUDIT_LOG_PATH': str(world/'audit.log'),
            'ENABLE_SCHEDULER': 'false', 'ENABLE_INGESTION_SYNC': 'false', 'ATOM_AGENT_EVOLUTION_ENABLED': 'false',
            'ATOM_CHAT_STREAMING': 'false', 'MEMORY_CONSOLIDATION_ENABLED': 'false',
            'ENABLE_EMAIL_ATTACHMENT_MEMORY_INDEX': 'false', 'ENABLE_BINARY_INGESTION': 'false',
            'ATOM_DB_SNAPSHOT_MIN_FREE_MB': '1099511627776', 'ATOM_EXCHANGE_MAINTENANCE_INTERVAL_MIN': '1000000',
            'ATOM_EMAIL_SEND_DISABLED': 'true', 'ATOM_ASSIGNMENT_ALLOW_LIVE_SEND': 'false',
            'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1'}
        return env
    def stop():
        nonlocal app
        if app is not None:
            app.terminate()
            try: app.wait(timeout=15)
            except subprocess.TimeoutExpired: app.kill(); app.wait(timeout=10)
            app = None
    def request(method, path, body=None, token=None, content_type='application/json',
                target_port=None):
        headers = {'Content-Type': content_type}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        conn = HTTPConnection('127.0.0.1', target_port or port, timeout=20)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def http(method, path, body=None, token=None, target_port=None):
        status, raw = request(method, path, json.dumps(body) if body is not None else None, token,
                              target_port=target_port)
        try:
            value = json.loads(raw)
        except ValueError:
            value = {}
        return status, value

    def upload_file(path, fields, filename, media_type, content, token):
        boundary = 'AtomRestore' + secrets.token_hex(12)
        multipart = b''.join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            for key, value in fields.items()
        )
        multipart += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f'Content-Type: {media_type}\r\n\r\n'
        ).encode() + content + f'\r\n--{boundary}--\r\n'.encode()
        status, raw = request('POST', path, multipart, token,
                              'multipart/form-data; boundary=' + boundary)
        require(status == 200, 'Restore fixture upload refused: ' + str(status))
        return json.loads(raw)

    def upload_office(canvas_id, content, token):
        return upload_file('/api/v1/office/upload', {'canvas_id': canvas_id},
                           'restore-fixture.docx',
                           'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                           content, token)

    def vector_store_manifest(directory):
        require(directory.is_dir() and not directory.is_symlink(), 'Owned vector directory missing')
        hashes = {}
        for path in sorted(directory.rglob('*')):
            require(not path.is_symlink(), 'Unexpected vector snapshot symlink')
            if path.is_file():
                hashes[str(path.relative_to(directory))] = hashlib.sha256(path.read_bytes()).hexdigest()
        require(bool(hashes), 'Vector snapshot has no files')
        return hashes

    def ok(method, path, body=None, token=None, expected=(200,), target_port=None):
        status, value = http(method, path, body, token, target_port=target_port)
        require(status in expected, 'Public route refused: ' + method + ' ' + path + ' status=' + str(status))
        return value
    def spawn(database, label):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0)); listener.listen(128)
        listen_port = listener.getsockname()[1]
        env = environment(database)
        # Existing canonical startup test gate, not an auth/DB dependency override.
        # PYTEST_VERSION alone leaves models_registration's optional imports intact.
        env['PYTEST_VERSION'] = 'hosted-restore-qualification'
        env['PORT'] = str(listen_port)
        env['ATOM_RESTORE_LISTEN_FD'] = str(listener.fileno())
        fixture_bootstrap = ''
        if vector_probe:
            env['EMBEDDING_PROVIDER'] = 'fastembed'
            fixture_bootstrap = (
                "from core.lancedb_handler import LanceDBHandler; "
                "LanceDBHandler.embed_text = lambda self, text: [1.0 if 'restore-vector-marker' in text else 0.0, "
                "0.0 if 'restore-vector-marker' in text else 1.0] + [0.0] * 382; "
            )
        log = world/(label+'.log'); logs.append(log)
        with log.open('wb') as handle:
            process = subprocess.Popen([sys.executable, '-c', CHILD_GUARD + fixture_bootstrap + "import uvicorn; uvicorn.run('main_api_app:app', host='127.0.0.1', port=int(os.environ['PORT']), fd=int(os.environ['ATOM_RESTORE_LISTEN_FD']))"],
                cwd=ROOT/'backend', env=env, stdout=handle, stderr=subprocess.STDOUT, pass_fds=(listener.fileno(),))
        listener.close()
        report['process_pids'].append(process.pid)
        end = time.monotonic()+90
        while time.monotonic()<end:
            require(process.poll() is None, 'API process exited before readiness')
            try:
                status, _ = http('GET','/health',target_port=listen_port)
                if status == 200: return process, listen_port
            except (OSError, HTTPException): pass
            time.sleep(.5)
        if process.poll() is None:
            process.terminate()
            try: process.wait(timeout=15)
            except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=10)
        raise RuntimeError('Canonical API readiness deadline')
    def start(database, label):
        nonlocal app, port
        app, port = spawn(database, label)
    def login(target_port=None):
        value = ok('POST','/api/auth/login', {'username':email,'password':password},
                   target_port=target_port)
        token = value.get('access_token') or (value.get('data') or {}).get('access_token')
        require(isinstance(token,str) and token, 'Login confirmation missing')
        return token
    def scope(token, target_port=None):
        value=ok('GET','/api/auth/me',token=token, target_port=target_port)
        return {key:value.get(key) for key in ['id','workspace_id','tenant_id','role']}
    def qualify_concurrent(principal):
        import concurrent.futures
        global STAGE
        stop()
        active = []

        def terminate(processes):
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)

        try:
            STAGE = 'concurrent_writes_start_listeners'
            first, first_port = spawn(SOURCE, 'concurrent-api-first')
            active.append(first)
            second, second_port = spawn(SOURCE, 'concurrent-api-second')
            active.append(second)
            require(first_port != second_port, 'Concurrent listeners must be independent')
            first_token = login(first_port)
            second_token = login(second_port)
            require(scope(first_token, first_port) == principal, 'First API principal changed')
            require(scope(second_token, second_port) == principal, 'Second API principal changed')
            require(scope(first_token, second_port) == principal, 'First token rejected by second API')
            require(scope(second_token, first_port) == principal, 'Second token rejected by first API')
            # Four lanes at 120 one-second-paced cycles plus a 0.25-second start
            # stagger bound this diagnostic at roughly two minutes.
            lanes_count, cycles_per_lane = 4, 120
            measured = lanes_count * cycles_per_lane
            require(measured == 480, 'Measured create bound must be 480')
            start_stagger, cycle_pace = 0.25, 1.0
            lanes = [
                (first_port, second_port, first_token, second_token) if index % 2 == 0
                else (second_port, first_port, second_token, first_token)
                for index in range(lanes_count)
            ]
            require({lane[0] for lane in lanes} == {first_port, second_port},
                    'Both listeners must accept authenticated writes')
            require(all(lane[0] != lane[1] for lane in lanes),
                    'Every measured write must be read cross-process')
            def p95(values):
                ordered = sorted(values)
                rank = (95 * len(ordered) + 99) // 100
                return ordered[max(0, rank - 1)]
            def client(index, clock, write_port, read_port, write_token, read_token):
                rows = []
                durations = {name: [] for name in
                             ('create', 'cross_listener_canvas_read', 'agents_read')}
                lane_start = clock + index * start_stagger
                for number in range(cycles_per_lane):
                    delay = lane_start + number * cycle_pace - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                    title = 'Concurrent Canvas ' + str(index) + ' ' + str(number)
                    started = time.monotonic()
                    created = ok('POST', '/api/canvas',
                                 {'title': title, 'canvas_type': 'markdown'},
                                 token=write_token, target_port=write_port)
                    durations['create'].append((time.monotonic() - started) * 1000)
                    canvas_id = created['canvas_id']
                    started = time.monotonic()
                    view = ok('GET', '/api/canvas/' + canvas_id, token=read_token,
                              target_port=read_port)
                    durations['cross_listener_canvas_read'].append(
                        (time.monotonic() - started) * 1000)
                    require(view['canvas_id'] == canvas_id and view['title'] == title
                            and view['canvas_type'] == 'markdown'
                            and view['action_type'] == 'create',
                            'Cross-process Canvas readback mismatch')
                    started = time.monotonic()
                    ok('GET', '/api/agents/', token=read_token, target_port=read_port)
                    durations['agents_read'].append((time.monotonic() - started) * 1000)
                    rows.append({'id': canvas_id, 'title': title,
                                 'audit_id': view['audit_id']})
                return {'rows': rows, 'durations': durations}
            STAGE = 'concurrent_writes_measure'
            samples = []
            operation_ms = {name: [] for name in
                            ('create', 'cross_listener_canvas_read', 'agents_read')}
            measured_start = time.monotonic()
            with concurrent.futures.ThreadPoolExecutor(max_workers=lanes_count) as pool:
                futures = [pool.submit(client, index, measured_start, *lane)
                           for index, lane in enumerate(lanes)]
                for future in futures:
                    result = future.result()
                    samples.extend(result['rows'])
                    for name, values in result['durations'].items():
                        operation_ms[name].extend(values)
            measured_duration_ms = round((time.monotonic() - measured_start) * 1000, 3)
            require(all(len(values) == measured for values in operation_ms.values()),
                    'Concurrent operation sample count incomplete')
            require(len(samples) == measured and len({row['id'] for row in samples}) == measured
                    and len({row['audit_id'] for row in samples}) == measured,
                    'Concurrent measured Canvas/audit identity incomplete')
            terminate(active)
            active.clear()
            STAGE = 'concurrent_writes_restart'
            first_after, first_after_port = spawn(SOURCE, 'concurrent-api-restarted-first')
            active.append(first_after)
            second_after, second_after_port = spawn(SOURCE, 'concurrent-api-restarted-second')
            active.append(second_after)
            require(first_after_port != second_after_port, 'Restarted listeners must be independent')
            first_after_token = login(first_after_port)
            second_after_token = login(second_after_port)
            require(scope(first_after_token, first_after_port) == principal
                    and scope(second_after_token, second_after_port) == principal,
                    'Restarted API principal changed')
            for row in samples:
                for target, token in ((first_after_port, first_after_token),
                                      (second_after_port, second_after_token)):
                    view = ok('GET', '/api/canvas/' + row['id'], token=token, target_port=target)
                    require(view['canvas_id'] == row['id'] and view['title'] == row['title']
                            and view['audit_id'] == row['audit_id'],
                            'Restarted API lost a measured Canvas')
            STAGE = 'concurrent_writes_audit'
            audit_counts = json.loads(sql(SOURCE,
                "SELECT coalesce(json_object_agg(canvas_id::text,total),'{}'::json) FROM "
                "(SELECT canvas_id,count(*) AS total FROM public.canvas_audit "
                "WHERE action_type='create' GROUP BY canvas_id) AS grouped;"))
            require(all(audit_counts.get(str(row['id'])) == 1 for row in samples),
                    'Exactly one create audit per Canvas required')
            loads = [json.loads(line) for line in (world/'guard-loads.jsonl').read_text().splitlines()]
            require(set(report['process_pids']).issubset({row['pid'] for row in loads}),
                    'Guard-load PID proof missing')
            report['concurrent_writes'] = {
                'isolated_postgresql': True,
                'independent_listeners': 2,
                'shared_database': True,
                'shared_jwt_configuration': True,
                'authenticated_writes_on_both': True,
                'clients': lanes_count,
                'lanes': lanes_count,
                'cycles_per_lane': cycles_per_lane,
                'measured_creates': len(samples),
                'cross_process_immediate_reads': True,
                'restarted_listeners': 2,
                'all_canvas_ids_preserved': True,
                'all_audit_ids_preserved': True,
                'exactly_one_create_audit_per_canvas': True,
                'workload': {
                    'paced': True,
                    'unit': 'milliseconds',
                    'total_cycles': measured,
                    'start_stagger_ms': int(start_stagger * 1000),
                    'cycle_pace_ms': int(cycle_pace * 1000),
                    'total_measured_duration_ms': measured_duration_ms,
                    'operations': {
                        name: {'count': len(values),
                               'total_ms': round(sum(values), 3),
                               'p95_ms': round(p95(values), 3)}
                        for name, values in operation_ms.items()
                    },
                },
            }
            report['python_guard_loaded_api_pids'] = report['process_pids']
            report.update(phase='passed',
                scope='Controlled PostgreSQL 15 bounded paced mixed authenticated Canvas write and agent read workload across two independent API listeners with restart readback')
            report['limits'] = [
                'Controlled disposable loopback PostgreSQL qualification using synthetic Canvas rows only.',
                'Two short-lived Uvicorn listeners share one test database and signing configuration in the same test window; no soak or production throughput claim.',
                'Structural identity and audit counts only; no Canvas content, credentials, or live data are published.',
            ]
        finally:
            terminate(active)
    def qualify_pitr(info, principal, source_identity):
        global STAGE
        nonlocal host_port

        def inside(*args, postgres=True, password=False):
            command = ['docker', 'exec']
            if postgres:
                command.extend(['--user', 'postgres'])
            if password:
                command.extend(['--env', 'PGPASSWORD'])
            command.extend([container, *args])
            process = subprocess.run(
                command, capture_output=True, env=pg_env if password else None, timeout=180)
            if process.returncode:
                report['command_failure'] = command_failure_summary(
                    args[0], process.returncode, process.stderr)
            require(process.returncode == 0, 'Owned PITR command refused at ' + STAGE)
            return process.stdout

        STAGE = 'physical_backup_directories'
        inside('install', '-d', '-o', 'postgres', '-g', 'postgres',
               '/pitr/wal', '/pitr/base', '/pitr/restored', postgres=False)
        STAGE = 'physical_backup_copy'
        inside('pg_basebackup', '-h', '127.0.0.1', '-U', 'postgres',
               '-D', '/pitr/base', '-X', 'stream', '-c', 'fast', password=True)
        STAGE = 'physical_backup_manifest'
        inside('pg_verifybackup', '/pitr/base')

        STAGE = 'pitr_source_material'
        start(SOURCE, 'pitr-source-writer')
        token = login()
        require(scope(token) == principal, 'Source writer principal changed')
        before = ok('POST', '/api/canvas',
                    {'title': 'Before the restore point', 'canvas_type': 'document'}, token=token)
        before_path = '/api/canvas/' + before['canvas_id']
        expected = ok('GET', before_path, token=token)
        target_lsn = sql(SOURCE, "SELECT pg_create_restore_point('atom_qualification');").strip()
        after = ok('POST', '/api/canvas',
                   {'title': 'After the restore point', 'canvas_type': 'document'}, token=token)
        after_path = '/api/canvas/' + after['canvas_id']
        require(before_path != after_path, 'PITR fixtures must be distinct')
        ok('GET', after_path, token=token)
        stop()
        segment = sql(SOURCE, 'SELECT pg_walfile_name(pg_current_wal_insert_lsn());').strip()
        require(bool(re.fullmatch(r'[0-9A-F]{24}', segment)), 'Invalid WAL segment identity')
        sql(SOURCE, 'SELECT pg_switch_wal();')
        for _ in range(60):
            found = subprocess.run(['docker', 'exec', container, 'test', '-s',
                                    '/pitr/wal/' + segment], capture_output=True, timeout=5)
            if found.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError('WAL archive deadline')

        STAGE = 'pitr_restore'
        inside('cp', '-a', '/pitr/base/.', '/pitr/restored/')
        # The pre-created backup and restore directories can retain install's
        # default mode. PostgreSQL requires private data-directory permissions.
        inside('chmod', '0700', '/pitr/restored')
        require(inside('stat', '-c', '%a', '/pitr/restored').strip() == b'700',
                'Restored data directory must be private')
        inside('touch', '/pitr/restored/recovery.signal')
        def capture_recovery_log():
            result = subprocess.run(
                ['docker', 'exec', '--user', 'postgres', container, 'cat', '/pitr/recovery.log'],
                capture_output=True, timeout=10)
            log = result.stdout.lower()
            markers = {
                'permission_denied': b'permission denied',
                'invalid_permissions': b'has invalid permissions',
                'wrong_ownership': b'has wrong ownership',
                'fatal_startup': b'fatal:',
                'configuration_error': b'configuration file',
                'port_unavailable': b'could not bind',
                'waiting_for_wal': b'waiting for wal',
                'archive_file_missing': b'no such file or directory',
                'restored_wal': b'restored log file',
                'named_target_reached': b'recovery stopping at restore point',
                'target_not_reached': b'ends before configured recovery target was reached',
                'promoted': b'archive recovery complete',
                'ready': b'database system is ready to accept connections',
            }
            report['pitr_recovery_diagnostics'] = {
                'log_available': result.returncode == 0,
                'log_bytes': len(log),
                'markers': sorted(name for name, marker in markers.items() if marker in log),
            }
            return log

        STAGE = 'pitr_start_recovery_process'
        try:
            inside('pg_ctl', '-D', '/pitr/restored', '-l', '/pitr/recovery.log',
                   '-o', "-p 5433 -c archive_mode=off "
                   "-c restore_command='cp /pitr/wal/%f %p' "
                   "-c recovery_target_name=atom_qualification "
                   "-c recovery_target_action=promote",
                   '-W', 'start')
        except RuntimeError:
            capture_recovery_log()
            raise
        STAGE = 'pitr_wait_for_recovery_target'
        for _ in range(90):
            result = subprocess.run(
                ['docker', 'exec', '--user', 'postgres', container,
                 'psql', '-XAt', '-p', '5433', '-U', 'postgres', '-d', SOURCE,
                 '-c', "SELECT NOT pg_is_in_recovery() AND current_setting('data_directory') = '/pitr/restored'"],
                capture_output=True, timeout=5)
            if result.returncode == 0 and result.stdout.strip() == b't':
                break
            time.sleep(1)
        else:
            capture_recovery_log()
            report['pitr_recovery_diagnostics']['last_probe_returncode'] = result.returncode
            report['pitr_recovery_diagnostics']['last_probe_said_false'] = result.stdout.strip() == b'f'
            raise RuntimeError('PITR target readiness deadline')
        STAGE = 'pitr_verify_recovery_target'
        replay_log = capture_recovery_log()
        require(b'recovery stopping at restore point "atom_qualification"' in replay_log,
                'Named recovery target not observed')

        mappings = info['NetworkSettings']['Ports']['5433/tcp']
        require(len(mappings) == 1 and mappings[0]['HostIp'] == '127.0.0.1',
                'PITR target must bind only loopback')
        host_port = int(mappings[0]['HostPort'])
        require(1024 <= host_port <= 65535, 'Invalid owned target port')
        for label in ('pitr-api-first', 'pitr-api-second'):
            STAGE = label
            start(SOURCE, label)
            require(http('GET', '/api/auth/me')[0] == 401, 'Unauthenticated read must refuse')
            token = login()
            require(scope(token) == principal, 'Recovered principal scope changed')
            require(ok('GET', before_path, token=token) == expected, 'Pre-target Canvas changed')
            require(http('GET', after_path, token=token)[0] == 404, 'Post-target Canvas survived')
            report['public_readbacks'].append({'phase': label, 'pre_target': 200,
                                               'post_target': 404, 'unauthenticated': 401})
            stop()

        require(len(set(report['process_pids'])) == 4, 'Four distinct API processes required')
        loads = [json.loads(line) for line in (world/'guard-loads.jsonl').read_text().splitlines()]
        require(set(report['process_pids']).issubset({row['pid'] for row in loads}),
                'Guard-load PID proof missing')
        report.update(
            phase='passed', scope='Controlled PostgreSQL 15 physical recovery to a named target',
            pitr={'source_version': source_identity['version'], 'base_manifest_verified': True,
                  'restore_point': 'atom_qualification', 'target_lsn': target_lsn,
                  'archived_segment': segment, 'target_observed': True,
                  'restored_distinct_data_directory': True},
        )

    def start_database_endpoint(target_port):
        import select
        import socketserver
        import threading

        class Relay(socketserver.BaseRequestHandler):
            def handle(self):
                try:
                    with socket.create_connection(('127.0.0.1', self.server.target_port), timeout=3) as upstream:
                        upstream.settimeout(None)
                        pair = {self.request: upstream, upstream: self.request}
                        while True:
                            readable, _, _ = select.select(list(pair), [], [], 30)
                            for source in readable:
                                payload = source.recv(65536)
                                if not payload:
                                    return
                                pair[source].sendall(payload)
                except OSError:
                    return

        server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Relay)
        server.daemon_threads = True
        server.target_port = target_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread

    def qualify_promotion(info, principal, canvas_path, expected):
        global STAGE
        nonlocal host_port
        original_primary_port = host_port
        interval_marks = {}
        def inside(*args, timeout=90):
            return subprocess.check_output(
                ['docker', 'exec', '--user', 'postgres', container, *args], timeout=timeout,
            ).decode().strip()
        def standby_sql(statement):
            return inside('psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-p', '5433',
                          '-d', SOURCE, '-c', statement)

        mappings = info['NetworkSettings']['Ports']['5433/tcp']
        require(len(mappings) == 1 and mappings[0]['HostIp'] == '127.0.0.1',
                'Standby must bind only loopback on the runner')
        promoted_port = int(mappings[0]['HostPort'])
        require(1024 <= promoted_port <= 65535 and promoted_port != host_port,
                'Standby port must be distinct')
        STAGE = 'promotion_streaming_backup'
        inside('pg_basebackup', '-U', 'postgres', '-D', '/pitr/standby',
               '-R', '-Xs', '-c', 'fast', timeout=180)
        STAGE = 'promotion_standby_start'
        inside('pg_ctl', '-D', '/pitr/standby', '-l', '/pitr/standby.log',
               '-o', '-h 0.0.0.0 -p 5433', '-w', 'start')
        require(standby_sql('SELECT pg_is_in_recovery()') == 't', 'Standby is not in recovery')
        STAGE = 'promotion_wal_replay'
        marker = sql(SOURCE, 'SELECT pg_current_wal_flush_lsn();').strip()
        require(bool(re.fullmatch(r'[0-9A-F]+/[0-9A-F]+', marker)), 'Invalid WAL position')
        for _ in range(60):
            if standby_sql(f"SELECT pg_last_wal_replay_lsn() >= '{marker}'::pg_lsn") == 't':
                break
            time.sleep(1)
        else:
            raise RuntimeError('Standby WAL replay deadline')

        source_app = app if reconnect else None
        if reconnect:
            require(source_app is not None and source_app.poll() is None, 'Source API stopped early')
        STAGE = 'promotion_primary_loss'
        interval_marks['promotion_primary_loss_started'] = time.monotonic()
        inside('pg_ctl', '-D', '/var/lib/postgresql/data', '-m', 'immediate', '-w', 'stop')
        primary = subprocess.run(
            ['docker', 'exec', container, 'pg_isready', '-h', '127.0.0.1', '-p', '5432'],
            capture_output=True, timeout=10,
        )
        require(primary.returncode == 2, 'Original primary still responds or probe failed')
        inside('pg_ctl', '-D', '/pitr/standby', '-w', 'promote')
        require(standby_sql('SELECT pg_is_in_recovery()') == 'f', 'Standby promotion failed')
        if reconnect:
            STAGE = 'promotion_switch_stable_endpoint'
            require(database_endpoint is not None, 'Stable endpoint is missing')
            database_endpoint.target_port = promoted_port
        host_port = promoted_port

        STAGE = 'promotion_application_cutover'
        if reconnect:
            require(app is source_app and app.poll() is None, 'Source API restarted during promotion')
        else:
            start(SOURCE, 'promoted-api-writer')
        token = login()
        require(scope(token) == principal, 'Principal changed after promotion')
        require(http('GET', canvas_path)[0] in (401, 403), 'Unauthenticated Canvas read succeeded')
        require(ok('GET', canvas_path, token=token) == expected, 'Pre-loss Canvas changed')
        interval_marks['promotion_first_authenticated_read_confirmed'] = time.monotonic()
        created = ok('POST', '/api/canvas',
                     {'title': 'Created after promotion', 'canvas_type': 'document'}, token=token)
        new_path = '/api/canvas/' + created['canvas_id']
        require(new_path != canvas_path, 'New Canvas identity was reused')
        material = ok('GET', new_path, token=token)
        if reconnect:
            require(app is source_app and app.poll() is None, 'Source API stopped after cutover')
        returned_path = returned_material = None
        if reconnect:
            STAGE = 'failback_reseed_original_endpoint'
            interval_marks['failback_reseed_started'] = time.monotonic()
            def return_sql(statement):
                return inside('psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-p', '5432',
                              '-d', SOURCE, '-c', statement)

            recovery_dir = '/pitr/return-standby'
            inside('pg_basebackup', '-p', '5433', '-U', 'postgres', '-D', recovery_dir,
                   '-R', '-Xs', '-c', 'fast', timeout=180)
            inside('pg_ctl', '-D', recovery_dir, '-l', '/pitr/return.log',
                   '-o', '-h 0.0.0.0 -p 5432', '-w', 'start')
            require(return_sql('SELECT pg_is_in_recovery()') == 't',
                    'Return endpoint is not a standby')
            STAGE = 'failback_wal_replay'
            return_marker = standby_sql('SELECT pg_current_wal_flush_lsn()')
            require(bool(re.fullmatch(r'[0-9A-F]+/[0-9A-F]+', return_marker)),
                    'Invalid failback WAL position')
            for _ in range(60):
                replayed = return_sql(f"SELECT pg_last_wal_replay_lsn() >= '{return_marker}'::pg_lsn")
                if replayed.strip() == 't':
                    break
                time.sleep(1)
            else:
                raise RuntimeError('Return standby WAL replay deadline')
            STAGE = 'failback_switch_stable_endpoint'
            inside('pg_ctl', '-D', '/pitr/standby', '-m', 'fast', '-w', 'stop')
            prior_writer = subprocess.run(
                ['docker', 'exec', container, 'pg_isready', '-h', '127.0.0.1', '-p', '5433'],
                capture_output=True, timeout=10,
            )
            require(prior_writer.returncode == 2, 'Previous writer still responds or probe failed')
            inside('pg_ctl', '-D', recovery_dir, '-w', 'promote')
            require(return_sql('SELECT pg_is_in_recovery()') == 'f',
                    'Return standby promotion failed')
            database_endpoint.target_port = original_primary_port
            host_port = original_primary_port
            STAGE = 'failback_running_application_read'
            token = login()
            require(scope(token) == principal, 'Principal changed after failback')
            require(ok('GET', canvas_path, token=token) == expected, 'Failback lost original Canvas')
            interval_marks['failback_first_authenticated_read_confirmed'] = time.monotonic()
            require(ok('GET', new_path, token=token) == material, 'Failback lost post-promotion Canvas')
            returned = ok('POST', '/api/canvas',
                          {'title': 'Created after failback', 'canvas_type': 'document'}, token=token)
            returned_path = '/api/canvas/' + returned['canvas_id']
            require(returned_path not in (canvas_path, new_path), 'Failback reused Canvas identity')
            returned_material = ok('GET', returned_path, token=token)
            require(app is source_app and app.poll() is None, 'Source API restarted during failback')
        stop()
        STAGE = 'promotion_fresh_application_read'
        start(SOURCE, 'promoted-api-reader')
        token = login()
        require(scope(token) == principal, 'Fresh reader principal changed')
        require(ok('GET', canvas_path, token=token) == expected, 'Fresh reader lost pre-loss Canvas')
        require(ok('GET', new_path, token=token) == material, 'Fresh reader lost post-promotion write')
        if returned_path is not None:
            require(ok('GET', returned_path, token=token) == returned_material,
                    'Fresh reader lost post-failback write')
            report['controlled_failback'] = {
                'return_standby_reseeded': True,
                'replay_barrier_reached': True,
                'prior_writer_stopped': True,
                'return_standby_promoted': True,
                'original_api_process_reconnected': True,
                'all_three_canvas_records_survived': True,
            }
        stop()
        require(len(set(report['process_pids'])) == (2 if reconnect else 3),
                'Unexpected number of API processes')
        loads = [json.loads(line) for line in (world/'guard-loads.jsonl').read_text().splitlines()]
        require(set(report['process_pids']).issubset({row['pid'] for row in loads}),
                'Guard-load PID proof missing')
        intervals = {}
        if ('promotion_primary_loss_started' in interval_marks
                and 'promotion_first_authenticated_read_confirmed' in interval_marks):
            intervals['promotion_primary_loss_to_first_authenticated_read'] = round(
                interval_marks['promotion_first_authenticated_read_confirmed']
                - interval_marks['promotion_primary_loss_started'], 3)
        if reconnect and ('failback_reseed_started' in interval_marks
                and 'failback_first_authenticated_read_confirmed' in interval_marks):
            intervals['failback_reseed_to_first_authenticated_read'] = round(
                interval_marks['failback_first_authenticated_read_confirmed']
                - interval_marks['failback_reseed_started'], 3)
        report['controlled_service_recovery'] = {
            'clock': 'time.monotonic',
            'unit': 'seconds',
            'intervals': intervals,
            'boundaries': {
                'promotion_primary_loss_to_first_authenticated_read': [
                    'promotion_primary_loss_started', 'promotion_first_authenticated_read_confirmed'],
                'failback_reseed_to_first_authenticated_read': [
                    'failback_reseed_started', 'failback_first_authenticated_read_confirmed'],
            },
            'caveat': 'Observed controlled disposable-loopback qualification only; not production RTO or RPO.',
        }
        report.update(
            phase='passed', scope='Controlled manual PostgreSQL promotion and Atom restart on the promoted database',
            executed_source=executed_source,
            standby_promotion={
                'replay_barrier_reached': True, 'primary_stopped': True, 'standby_promoted': True,
                'same_principal': True, 'authenticated_canvas_preserved': True,
                'new_canvas_survives_fresh_api_process': True,
            },
        )

        if reconnect:
            report['scope'] = 'Controlled manual PostgreSQL promotion and failback with a running Atom API'
            report['standby_promotion']['original_api_process_reconnected'] = True
            report['standby_promotion']['stable_loopback_endpoint_switched'] = True
        report['diagnostic'] = ('controlled_manual_database_failback' if reconnect
                                else 'controlled_manual_database_promotion')
        report['limits'] = [
            'Controlled disposable loopback ' + ('failback' if reconnect else 'promotion')
            + ' qualification; not ordinary production operation.',
            'Recorded monotonic intervals are observed diagnostic durations only; they are not production RTO or RPO.',
            'Synthetic qualification data only; no user data, credentials, external services, or real failover targets are used.',
            'Single container and short-lived test window; no soak, multiworker, or kernel-wide egress proof.',
        ]

    port = 0
    try:
        STAGE='owned_container_creation'
        existing = subprocess.check_output(['docker','ps','-a','--filter','name=^/'+owned_name+'$','--format','{{.ID}}'],text=True).strip()
        require(not existing, 'Refuse an existing container name')
        pitr_mounts = ['--tmpfs', '/pitr:rw,nosuid,size=536870912',
                       '--publish', '127.0.0.1::5433'] if (pitr or promotion) else []
        pitr_config = ['-c', 'archive_mode=on', '-c', 'wal_level=replica',
                       '-c', "archive_command=test ! -f /pitr/wal/%f && cp %p /pitr/wal/%f"] if pitr else []
        database_command = ['postgres:15', *pitr_config]
        if promotion:
            # Keep the disposable container alive when its primary stops.
            database_command = [
                '--entrypoint', 'bash', 'postgres:15', '-c',
                'docker-entrypoint.sh postgres & wait || true; exec sleep infinity',
            ]
        created = subprocess.run(['docker','run','--detach','--rm','--name',owned_name,
            '--label','atom.restore.run='+run_id,'--label','atom.restore.source='+executed_source,
            '--memory=512m','--cpus=1','--tmpfs','/var/lib/postgresql/data:rw,nosuid,size=268435456','--publish','127.0.0.1::5432',
            *pitr_mounts,'--env','POSTGRES_PASSWORD','--env','POSTGRES_DB='+SOURCE,*database_command],
            env=dict(os.environ,POSTGRES_PASSWORD=database_password),capture_output=True,text=True,timeout=180)
        require(created.returncode==0, 'Owned container creation refused')
        container=created.stdout.strip()
        require(bool(re.fullmatch(r'[0-9a-f]{64}',container)), 'Created container identity malformed')
        info=json.loads(subprocess.check_output(['docker','inspect',container],text=True))[0]
        require(info['Id']==container and info['Name']=='/'+owned_name and info['Config']['Image']=='postgres:15', 'Owned image/name identity mismatch')
        require(info['HostConfig']['Memory']==512*1024**2 and info['HostConfig']['NanoCpus']==10**9,'Owned resource limits mismatch')
        require('/var/lib/postgresql/data' in info['HostConfig']['Tmpfs'] and not any(m['Type'] in ('bind','volume') for m in info['Mounts']),'Only owned tmpfs database storage permitted')
        require(info['Config']['Labels'].get('atom.restore.run')==run_id and info['Config']['Labels'].get('atom.restore.source')==executed_source,'Owned labels mismatch')
        mappings=info['NetworkSettings']['Ports']['5432/tcp']
        require(len(mappings)==1 and mappings[0]['HostIp']=='127.0.0.1','PostgreSQL must bind only loopback')
        host_port=int(mappings[0]['HostPort']);require(1024<=host_port<=65535,'Invalid owned port')
        ready=False
        for _ in range(90):
            check=subprocess.run(['docker','exec',container,'pg_isready','-h','127.0.0.1','-U','postgres','-d',SOURCE],capture_output=True,timeout=5)
            if check.returncode==0:ready=True;break
            time.sleep(1)
        require(ready,'Owned PostgreSQL readiness deadline')
        report['container']={'name':owned_name,'image':'postgres:15','loopback_only':True,'memory_bytes':info['HostConfig']['Memory'],'nano_cpus':info['HostConfig']['NanoCpus'],'credential_origin':'runtime generated; private process/container environment, not Git or proof artifacts','storage':'owned tmpfs only'}
        STAGE='fresh_initializer'
        source_identity=identity(SOURCE)
        require(sql(SOURCE,"SELECT count(*) FROM pg_tables WHERE schemaname='public';").strip()=='0','Source database must be empty')
        init_log=world/'initializer.log';logs.append(init_log)
        with init_log.open('wb') as handle:
            result=subprocess.run([sys.executable,'-c',CHILD_GUARD + "import runpy; runpy.run_path('scripts/initialize_postgres.py', run_name='__main__')"],cwd=ROOT/'backend',env=environment(SOURCE),stdout=handle,stderr=subprocess.STDOUT,timeout=180)
        require(result.returncode==0,'Existing fresh initializer refused')
        STAGE='canonical_source_setup'
        if reconnect:
            database_endpoint, endpoint_thread = start_database_endpoint(host_port)
            primary_host_port = host_port
            host_port = database_endpoint.server_address[1]
        start(SOURCE,'source-api')
        if reconnect:
            host_port = primary_host_port
        registered=ok('POST','/api/auth/register',{'email':email,'password':password,'first_name':'Restore','last_name':'Fixture'})
        token=registered['access_token'];principal=scope(token)
        require(all(principal.get(k) for k in ['id','workspace_id','tenant_id']),'Canonical principal scope incomplete')
        canvas=ok('POST','/api/canvas',{'title':'Restored qualification canvas','canvas_type':'document'},token=token)
        canvas_id=canvas['canvas_id']
        source_canvas=ok('GET','/api/canvas/'+canvas_id,token=token)
        rule=ok('POST','/api/autonomy/never-rules',{'name':'Qualification human decision','match':{'domain':['finance']},'enabled':True},token=token,expected=(201,))['rule']
        source_rules=ok('GET','/api/autonomy/never-rules',token=token)
        if office_probe:
            STAGE = 'office_source_upload'
            content = office_fixture()
            digest = hashlib.sha256(content).hexdigest()
            uploaded = upload_office(canvas_id, content, token)
            require(uploaded['sha256'] == digest, 'Office upload digest mismatch')
            stored = Path(uploaded['file_path'])
            require(stored.is_file() and not stored.is_symlink()
                    and stored.resolve().parent == (world / 'office').resolve(),
                    'Office fixture is outside owned scratch storage')
            download = '/api/v1/office/download?' + urlencode({
                'file_path': str(stored), 'canvas_id': canvas_id,
            })
            require(request('GET', download, token=token) == (200, content),
                    'Source authenticated office readback mismatch')
            source_canvas = ok('GET', '/api/canvas/' + canvas_id, token=token)
        if vector_probe:
            STAGE = 'vector_source_upload'
            marker = 'restore-vector-marker'
            uploaded_doc = upload_file('/api/documents/upload', {}, 'restore-vector.txt', 'text/plain',
                                       f'{marker} controlled workspace document.\n'.encode(), token)
            doc_id = uploaded_doc['id']
            vector_query = '/api/documents/search?' + urlencode({'q': marker})
            def matching_vector(results):
                return [row for row in results['results']
                        if row.get('metadata', {}).get('doc_id') == doc_id
                        and marker in row.get('content_preview', '')]
            require(bool(matching_vector(ok('GET', vector_query, token=token))),
                    'Source vector search did not return uploaded fixture')
            workspace = str(principal['workspace_id'])
            require(Path(workspace).name == workspace and workspace not in ('.', '..'),
                    'Unexpected workspace identifier')
            vector_dir = world / 'lance' / workspace
        if concurrent_probe:
            qualify_concurrent(principal)
            print(json.dumps({'phase': report['phase'], 'source_prefix': report['source_prefix'],
                              'concurrent_clients': report['concurrent_writes']['clients'],
                              'measured_creates': report['concurrent_writes']['measured_creates']}))
            return
        if not reconnect:
            stop()
        token = None
        if promotion:
            qualify_promotion(info, principal, '/api/canvas/' + canvas_id, source_canvas)
            return
        if pitr:
            qualify_pitr(info, principal, source_identity)
            print(json.dumps({'phase': report['phase'], 'source_prefix': report['source_prefix'],
                              'restored_api_processes': len(report['public_readbacks'])}))
            return
        STAGE='seed_changed_lineage_tombstone'
        # Synthetic SQL-only tombstone; no file is advertised as accessible.
        sql(SOURCE,"INSERT INTO dataset_entries(id,source,external_id,content_hash,entity_name,dataset_name,parquet_path,status,source_document_id) VALUES ('restore-removed-source','qualification','removed-source','synthetic-version','Qualification','restore_removed_source','/not-materialized-removed.parquet','removed','restore-original-document');")
        STAGE='stopped_source_snapshot'
        require(sql(SOURCE,"SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND backend_type='client backend' AND pid<>pg_backend_pid();").strip()=='0','Source still has application clients')
        before=snapshot(SOURCE)
        if office_probe:
            STAGE = 'office_storage_snapshot'
            office_snapshot = stored.read_bytes()
            require(office_snapshot == content, 'Stopped source file bytes changed')
            quarantine = world / 'office-source-original.docx'
            require(not quarantine.exists(), 'Office quarantine already exists')
            stored.rename(quarantine)
            require(not stored.exists() and quarantine.read_bytes() == office_snapshot,
                    'Original file was not isolated from the restore path')
        if vector_probe:
            STAGE = 'vector_storage_snapshot'
            vector_manifest = vector_store_manifest(vector_dir)
            vector_snapshot = world / 'lance-vector-snapshot'
            vector_original = world / 'lance-vector-original'
            require(not vector_snapshot.exists() and not vector_original.exists(),
                    'Fresh vector snapshot paths required')
            shutil.copytree(vector_dir, vector_snapshot)
            require(vector_store_manifest(vector_snapshot) == vector_manifest,
                    'Vector snapshot byte manifest mismatch')
            vector_dir.rename(vector_original)
            require(not vector_dir.exists(), 'Source vector store remained accessible')
        require('action_autonomy_rules' in before['tables'] and before['tables']['action_autonomy_rules']['rows']==1,'New autonomy material missing')
        report['source_identity']={k:source_identity[k] for k in ['database','version','schema','encoding','collation','ctype','locale_provider']}
        STAGE='dump_and_empty_target'
        archive=world/'database.dump'
        with archive.open('wb') as handle: pg('pg_dump',['-U','postgres','-d',SOURCE,'--format=custom','--no-owner','--no-acl'],output=handle)
        require(snapshot(SOURCE)==before,'Source changed while writers stopped')
        pg('createdb',['-U','postgres','--template=template0','--encoding=UTF8',TARGET])
        target_identity=identity(TARGET)
        require(target_identity['cluster']==source_identity['cluster'],'Target cluster identity mismatch')
        require(all(target_identity[k]==source_identity[k] for k in ['version','encoding','collation','ctype','locale_provider']), 'Target locale/type environment mismatch')
        require(sql(TARGET,"SELECT count(*) FROM pg_tables WHERE schemaname='public';").strip()=='0','Restore target must be empty')
        STAGE='single_transaction_restore'
        pg('pg_restore',['-U','postgres','-d',TARGET,'--exit-on-error','--single-transaction','--no-owner','--no-acl'],data=archive.read_bytes())
        STAGE='exact_sql_snapshot_comparison'
        restored=snapshot(TARGET)
        (out/'source-snapshot.json').write_text(json.dumps(before,indent=2)+'\n')
        (out/'restored-snapshot.json').write_text(json.dumps(restored,indent=2)+'\n')
        report['snapshot_component_equal']={key: before[key]==restored.get(key) for key in before}
        report['raw_schema_deparse_equal'] = catalog_debug[SOURCE]['raw_schema_catalog_sha256'] == catalog_debug[TARGET]['raw_schema_catalog_sha256']
        report['status_check_truth'] = {SOURCE:status_check_truth(SOURCE), TARGET:status_check_truth(TARGET)}
        original_check = sql(SOURCE,"SELECT pg_get_constraintdef(k.oid) FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname='canvas_grade_runs' AND k.conname='ck_canvas_grade_runs_status';").strip()
        require(original_check.count("'pending'")==1, 'Expected status sentinel not present once')
        altered_check = original_check.replace("'pending'", "'qualification_changed_status'", 1)
        canonical_original,_ = canonical_check(SOURCE,'canvas_grade_runs',original_check)
        canonical_altered,_ = canonical_check(SOURCE,'canvas_grade_runs',altered_check)
        require(canonical_original != canonical_altered, 'Changed CHECK collapsed during comparison')
        report['changed_check_stays_distinct'] = True

        require(restored==before,'Exact SQL content/catalog/sequence/heads restore mismatch')
        report.update(sql_tables=len(before['tables']),migration_heads=before['heads'],canonical_sql_snapshot_equal=True,schema_catalog_hash_format='postgresql15_check_reparse_v1',source_unchanged_during_dump=True,
            archive_bytes=archive.stat().st_size,archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),target_empty_before_restore=True)
        if vector_probe:
            STAGE = 'restored-sql-without-vector-files'
            start(TARGET, 'restored-api-no-vector')
            token = login()
            require(scope(token) == principal, 'Restored vector negative principal changed')
            empty = ok('GET', vector_query, token=token)
            require(empty['total_count'] == 0, 'SQL-only restore unexpectedly returned vectors')
            stop(); token = None
            if vector_dir.exists():
                vector_dir.rename(world / 'lance-vector-negative')
            shutil.copytree(vector_snapshot, vector_dir)
            require(vector_store_manifest(vector_dir) == vector_manifest,
                    'Restored vector byte manifest mismatch')
            report['vector_store_restore'] = {
                'sql_only_results': 0, 'byte_manifest_equal_before_start': True,
                'file_count': len(vector_manifest), 'embedding': 'deterministic synthetic vector',
                'readbacks': [],
            }
        for label in ['restored-api-first','restored-api-second']:
            STAGE=label;start(TARGET,label)
            require(http('GET','/api/auth/me')[0]==401,'Unauthenticated read must refuse')
            token=login();require(scope(token)==principal,'Restored principal/scope changed')
            require(ok('GET','/api/canvas/'+canvas_id,token=token)==source_canvas,'Restored canonical canvas changed')
            require(ok('GET','/api/autonomy/never-rules',token=token)==source_rules,'Restored owner exception changed')
            if office_probe:
                require(request('GET', download)[0] == 401,
                        'Unauthenticated office download must refuse')
                if label == 'restored-api-first':
                    require(request('GET', download, token=token)[0] == 404,
                            'Restored SQL alone unexpectedly served the missing file')
                    with stored.open('xb') as restored_file:
                        restored_file.write(office_snapshot)
                    report['office_file_restore'] = {
                        'sql_only_status': 404, 'expected_sha256': digest,
                        'bytes': len(office_snapshot), 'readbacks': [],
                    }
                require(request('GET', download, token=token) == (200, office_snapshot),
                        'Restored authenticated office bytes mismatch')
                require(quarantine.read_bytes() == office_snapshot,
                        'Quarantined source file changed')
                report['office_file_restore']['readbacks'].append({
                    'phase': label, 'authorized_status': 200,
                    'unauthenticated_status': 401, 'exact_bytes': True,
                })
            if vector_probe:
                require(http('GET', vector_query)[0] == 401,
                        'Unauthenticated vector search must refuse')
                require(bool(matching_vector(ok('GET', vector_query, token=token))),
                        'Restored vector search did not return original fixture')
                require(vector_store_manifest(vector_original) == vector_manifest,
                        'Original vector files changed after restore')
                report['vector_store_restore']['readbacks'].append({
                    'phase': label, 'same_document_and_content': True, 'unauthenticated': 401,
                })
            report['public_readbacks'].append({'phase':label,'login':200,'same_principal_scope':True,'same_canvas':True,'same_never_rules':True,'unauthenticated':401})
            stop();token=None
        if office_probe:
            report['scope'] += '; one isolated canvas-bound office file restored from its stopped source snapshot'
            report['office_file_restore']['original_quarantined'] = True
        if vector_probe:
            report['scope'] += '; one isolated workspace vector store with controlled embeddings'
        require(len(set(report['process_pids'])) == (4 if vector_probe else 3),
                'Distinct API process proof incomplete')
        require(snapshot(SOURCE)==before,'Source changed after restored API readbacks')
        loads=[json.loads(line) for line in (world/'guard-loads.jsonl').read_text().splitlines()]
        require(set(report['process_pids']).issubset({row['pid'] for row in loads}),'Guard-load PID proof missing')
        report['python_guard_loaded_api_pids']=report['process_pids']
        report.update(phase='passed',canonical_auth_override=False,model_inference_requested_by_harness=False,
            provider_transport_counter='not instrumented; no provider/model action requested; Python external networking denied',
            auth_bookkeeping='Normal source registration and restored logins write auth/session/audit bookkeeping after the exact restore comparison.',
            limits=['Controlled existing startup test gate; not ordinary production boot or browser proof.','Python socket guard plus explicit loopback PostgreSQL; not kernel-wide egress qualification.','Only the recorded SQL and optional single office file are covered; other files and vector workloads, roles/ACLs/extensions/PITR/container restart/multiworker/soak remain outside this run.','Synthetic archive remains private on disposable runner; no user backup was read.'])
    finally:
        stop()
        if database_endpoint is not None:
            database_endpoint.shutdown()
            database_endpoint.server_close()
            endpoint_thread.join(timeout=5)
        cleanup_ok = True
        if container:
            checked=subprocess.run(['docker','inspect',container],capture_output=True,text=True,timeout=15)
            if checked.returncode:
                report['owned_container_cleanup']='already_absent'
            else:
                current=json.loads(checked.stdout)[0]
                owned=(current['Id']==container and current['Name']=='/'+owned_name
                    and current['Config']['Image']=='postgres:15'
                    and current['Config']['Labels'].get('atom.restore.run')==run_id
                    and current['Config']['Labels'].get('atom.restore.source')==executed_source)
                if owned:
                    removed=subprocess.run(['docker','rm','--force',container],capture_output=True,timeout=30)
                    absent=subprocess.run(['docker','inspect',container],capture_output=True,timeout=15)
                    cleanup_ok=removed.returncode==0 and absent.returncode!=0
                    report['owned_container_cleanup']='removed_and_absent' if cleanup_ok else 'not_certified'
                else:
                    cleanup_ok=False;report['owned_container_cleanup']='refused_identity_mismatch'
        if not cleanup_ok:report['phase']='incomplete'
        report['last_stage']=STAGE
        report['catalog_roundtrip_diagnostics']=catalog_debug
        blocked=world/'blocked-network.jsonl'
        report['blocked_python_network_attempts']=len(blocked.read_text().splitlines()) if blocked.exists() else 0
        diagnostics=[]
        for log in logs:
            text=log.read_text(errors='replace')
            diagnostics.append({'log':log.name,'bytes':log.stat().st_size,
                'traceback_frames':re.findall(r'^\s*File "([^"\n]+)", line (\d+), in ([^\n]+)',text,re.M),
                'exception_types':re.findall(r'^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Violation)):',text,re.M),
                **({'connection_error_markers': {label: phrase in text.lower() for label, phrase in (
                    ('connection_refused', 'connection refused'),
                    ('closed_unexpectedly', 'closed the connection unexpectedly'),
                    ('auth_refused', 'password authentication failed'),
                    ('read_only', 'read-only'),
                    ('timeout', 'timeout expired'),
                    ('ssl', 'ssl error'),
                )}} if reconnect else {})})
        (out/'diagnostics.json').write_text(json.dumps(diagnostics,indent=2)+'\n')
        (out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
        require(cleanup_ok, 'Owned container cleanup not certified')
    print(json.dumps({'phase':report['phase'],'source_prefix':report['source_prefix'],'sql_tables':report['sql_tables'],'restored_api_processes':len(report['public_readbacks'])}))


if __name__=='__main__':
    try: main()
    except Exception as exc:
        print(json.dumps({'phase':'qualification_not_passed','stage':STAGE,'error_type':type(exc).__name__}))
        raise SystemExit(1)
