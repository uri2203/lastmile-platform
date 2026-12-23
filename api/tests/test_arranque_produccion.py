"""
Arranque y despliegue:
  - En produccion sin DATABASE_URL de PostgreSQL el arranque se aborta (antes
    caia a SQLite efimero sin avisar).
  - Datos demo (admin/admin123...) solo con SEED_DEMO=true; el catalogo de
    planes si se crea siempre.
  - CORS nunca queda en '*' con credenciales.
  - El superadmin del entrypoint se crea solo si no existe.
  - Configs de Render/Fly/Docker/nginx coherentes.
"""
import os
import re
import subprocess
import sys

import pytest
import yaml

API = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(API)
sys.path.insert(0, API)


def _run(code, env_extra, tmp_path):
    env = {k: v for k, v in os.environ.items()
           if k not in ('DATABASE_URL', 'RENDER', 'FLASK_ENV', 'SEED_DEMO', 'ALLOW_SQLITE_IN_PRODUCTION')}
    env.update({'DATA_DIR': str(tmp_path), 'FLASK_SECRET_KEY': 'x', 'PYTHONWARNINGS': 'ignore'})
    env.update(env_extra)
    return subprocess.run([sys.executable, '-c', code], cwd=API, env=env,
                          capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize('extra', [{'FLASK_ENV': 'production'}, {'RENDER': 'true'}])
def test_produccion_sin_database_url_aborta(tmp_path, extra):
    r = _run('import db', extra, tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert 'DATABASE_URL' in r.stdout
    assert not (tmp_path / 'lastmile.db').exists()


def test_produccion_con_url_no_postgres_aborta(tmp_path):
    r = _run('import db', {'FLASK_ENV': 'production', 'DATABASE_URL': 'mysql://x'}, tmp_path)
    assert r.returncode == 1


def test_sqlite_en_produccion_solo_si_se_pide(tmp_path):
    r = _run('import db; print("OK", db.USE_POSTGRES)',
             {'FLASK_ENV': 'production', 'ALLOW_SQLITE_IN_PRODUCTION': 'true'}, tmp_path)
    assert r.returncode == 0 and 'OK False' in r.stdout, r.stdout + r.stderr


_PROBE = (
    "import io, contextlib\n"
    "with contextlib.redirect_stdout(io.StringIO()):\n"
    "    import server\n"
    "from db import query\n"
    "print('ADMIN', len(query(\"SELECT 1 FROM USUARIOS WHERE USU_USUARIO='admin'\")))\n"
    "print('PLANES', query('SELECT COUNT(*) AS N FROM SAAS_PLANES')[0]['N'])\n"
)


def test_sin_seed_demo_no_hay_admin_admin123(tmp_path):
    r = _run(_PROBE, {'FLASK_ENV': 'testing'}, tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    assert 'ADMIN 0' in r.stdout
    assert 'PLANES 3' in r.stdout  # el catalogo de planes no es demo


def test_con_seed_demo_si_siembra(tmp_path):
    r = _run(_PROBE, {'FLASK_ENV': 'testing', 'SEED_DEMO': 'true'}, tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    assert 'ADMIN 1' in r.stdout
    assert 'PLANES 3' in r.stdout


# ---------------------------------------------------------------- CORS

def test_cors_nunca_comodin(monkeypatch):
    import server
    for var in ('ALLOWED_ORIGINS', 'RENDER_EXTERNAL_URL', 'PUBLIC_ORIGIN', 'RENDER', 'FLASK_ENV'):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('FLASK_ENV', 'production')
    assert server._build_allowed_origins() == [server.PUBLIC_ORIGIN_DEFAULT]
    monkeypatch.setenv('RENDER_EXTERNAL_URL', 'https://algo.onrender.com/')
    assert server._build_allowed_origins() == ['https://algo.onrender.com', server.PUBLIC_ORIGIN_DEFAULT]
    monkeypatch.setenv('ALLOWED_ORIGINS', 'https://a.mx, *, https://b.mx')
    assert server._build_allowed_origins() == ['https://a.mx', 'https://b.mx']
    assert '*' not in server.ALLOWED_ORIGINS


def test_cors_no_refleja_origen_ajeno():
    from server import app
    c = app.test_client()
    r = c.get('/api/health', headers={'Origin': 'https://evil.example'})
    assert r.headers.get('Access-Control-Allow-Origin') not in ('*', 'https://evil.example')


# ---------------------------------------------------------------- superadmin

def test_superadmin_del_arranque_no_se_reescribe():
    from create_superadmin import ensure_superadmin
    from db import query, execute
    from security import verify_password
    execute("DELETE FROM USUARIOS WHERE USU_USUARIO='tt_boot'")
    try:
        accion, _ = ensure_superadmin('tt_boot', 'Primera123')
        assert accion == 'creado'
        # La contrasena se cambio desde la app...
        from security import hash_password
        execute("UPDATE USUARIOS SET USU_PASS=? WHERE USU_USUARIO='tt_boot'", [hash_password('DesdeLaApp456')])
        # ...y el siguiente arranque NO la pisa
        accion, _ = ensure_superadmin('tt_boot', 'Primera123')
        assert accion.startswith('sin cambios')
        row = query("SELECT USU_PASS FROM USUARIOS WHERE USU_USUARIO='tt_boot'")[0]
        assert verify_password('DesdeLaApp456', row['USU_PASS'])
        # Con FORCE_SUPERADMIN_RESET si
        ensure_superadmin('tt_boot', 'Primera123', force_reset=True)
        row = query("SELECT USU_PASS FROM USUARIOS WHERE USU_USUARIO='tt_boot'")[0]
        assert verify_password('Primera123', row['USU_PASS'])
    finally:
        execute("DELETE FROM USUARIOS WHERE USU_USUARIO='tt_boot'")


def test_superadmin_no_promueve_homonimo_de_un_tenant():
    from create_superadmin import create_or_update_superadmin
    from db import query, execute
    from security import hash_password
    execute("DELETE FROM USUARIOS WHERE USU_USUARIO='tt_homonimo'")
    execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_ROL, USU_ACTIVO) "
            "VALUES (2, 'tt_homonimo', ?, 'Tenant', 'admin', 'S')", [hash_password('Tenant123x')])
    try:
        create_or_update_superadmin('tt_homonimo', 'Plataforma123')
        rows = query("SELECT USU_EMP_ID, USU_ROL FROM USUARIOS WHERE USU_USUARIO='tt_homonimo' ORDER BY USU_ID")
        assert rows[0] == {'USU_EMP_ID': 2, 'USU_ROL': 'admin'}
        assert rows[1]['USU_ROL'] == 'superadmin'
    finally:
        execute("DELETE FROM USUARIOS WHERE USU_USUARIO='tt_homonimo'")


# ---------------------------------------------------------------- configs

def _read(*parts):
    with open(os.path.join(ROOT, *parts)) as f:
        return f.read()


def test_render_yaml_coherente():
    svc = yaml.safe_load(_read('render.yaml'))['services'][0]
    assert 'disk' not in svc  # Render free no admite discos
    assert '--max-requests' not in svc['startCommand']
    keys = {e['key'] for e in svc['envVars']}
    for k in ('DATABASE_URL', 'SUPABASE_URL', 'SUPABASE_SERVICE_KEY', 'RESEND_API_KEY', 'GROQ_API_KEY',
              'GROQ_API_KEYS', 'GEMINI_API_KEY', 'TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'FACTURAPI_API_KEY',
              'STRIPE_PRICE_STARTER', 'STRIPE_PRICE_PRO', 'STRIPE_PRICE_ENTERPRISE', 'MP_WEBHOOK_SECRET',
              'ALLOWED_ORIGINS', 'VAPID_PUBLIC_KEY', 'VAPID_PRIVATE_KEY', 'SEED_DEMO', 'TRUSTED_PROXIES',
              'SUPERADMIN_USER', 'SUPERADMIN_PASS'):
        assert k in keys, k
    seed = [e for e in svc['envVars'] if e['key'] == 'SEED_DEMO'][0]
    assert str(seed.get('value')).lower() == 'false'


def test_entrypoint_sin_max_requests_y_superadmin_if_missing():
    sh = _read('api', 'entrypoint.sh')
    cmd = [ln for ln in sh.splitlines() if not ln.strip().startswith('#')]
    assert not any('--max-requests' in ln for ln in cmd)
    assert 'create_superadmin.py --if-missing' in sh


def test_puertos_alineados_fly_docker():
    port = re.search(r'ENV PORT=(\d+)', _read('Dockerfile')).group(1)
    fly = _read('api', 'fly.toml')
    assert re.search(r'internal_port\s*=\s*(\d+)', fly).group(1) == port
    assert '${PORT:-' + port + '}' in _read('api', 'entrypoint.sh')


def test_nginx_body_y_csp():
    conf = _read('nginx.conf')
    assert re.search(r'client_max_body_size\s+12m;', conf)
    csp = re.search(r'Content-Security-Policy "([^"]+)"', conf).group(1)
    for src in ('https://cdn.socket.io', 'https://unpkg.com', 'https://cdn.jsdelivr.net', 'https://cdnjs.cloudflare.com'):
        assert src in csp
    assert "frame-ancestors 'none'" in csp


def test_una_sola_publicacion_de_imagen_docker():
    wf_dir = os.path.join(ROOT, '.github', 'workflows')
    publican = []
    for name in sorted(os.listdir(wf_dir)):
        if not name.endswith(('.yml', '.yaml')):
            continue
        text = _read('.github', 'workflows', name)
        if 'docker/build-push-action' in text:
            publican.append(name)
    assert publican == ['docker.yml'], publican
    wf = _read('.github', 'workflows', 'docker.yml')
    # Conserva lo que aportaba docker-deploy.yml
    assert 'value=latest' in wf and 'workflow_dispatch' in wf and "visibility='public'" in wf
