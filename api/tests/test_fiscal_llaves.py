"""/api/fiscal/config: solo admin, llaves enmascaradas y cifradas en reposo."""
from db import execute, query


def _tok(client, u, p):
    return client.post('/api/auth/login', json={'user': u, 'pass': p}).get_json()['token']


def _h(t):
    return {'Authorization': f'Bearer {t}'}


def test_chofer_y_cliente_no_leen_config_fiscal(client, _seed):
    for u, p in (('chofer1', 'chof123'), ('cliente1', 'clie123'), ('operador', 'oper123')):
        r = client.get('/api/fiscal/config', headers=_h(_tok(client, u, p)))
        assert r.status_code == 403


def test_llaves_enmascaradas_cifradas_y_put_no_pisa(client, _seed):
    from field_crypto import decrypt, is_encrypted
    a = _tok(client, 'admin3', 'admin123')
    r = client.put('/api/fiscal/config', headers=_h(a),
                   json={'country_code': 'MX', 'api_key': 'pac_live_ABCDEFGH1234', 'api_secret': 'SECRETO9876'})
    assert r.status_code == 200
    row = query("SELECT TFC_API_KEY, TFC_API_SECRET FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=3")[0]
    assert is_encrypted(row['TFC_API_KEY']) and 'pac_live' not in row['TFC_API_KEY']
    assert decrypt(row['TFC_API_KEY']) == 'pac_live_ABCDEFGH1234'
    assert decrypt(row['TFC_API_SECRET']) == 'SECRETO9876'

    cfg = client.get('/api/fiscal/config', headers=_h(a)).get_json()['config']
    assert cfg['TFC_API_KEY'] == '****1234'
    assert cfg['TFC_API_SECRET'] == '****9876'

    # el formulario reenvia lo enmascarado: no debe pisar la llave real
    r = client.put('/api/fiscal/config', headers=_h(a),
                   json={'country_code': 'MX', 'api_key': cfg['TFC_API_KEY'], 'base_url': 'https://pac.example'})
    assert r.status_code == 200
    row = query("SELECT TFC_API_KEY, TFC_API_SECRET, TFC_BASE_URL FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=3")[0]
    assert decrypt(row['TFC_API_KEY']) == 'pac_live_ABCDEFGH1234'
    assert decrypt(row['TFC_API_SECRET']) == 'SECRETO9876'
    assert row['TFC_BASE_URL'] == 'https://pac.example'


def test_migracion_transparente_de_llaves_en_claro(client, _seed):
    import server
    from field_crypto import decrypt, is_encrypted
    execute("DELETE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=2")
    execute("INSERT INTO TENANT_FISCAL_CONFIG (EMP_ID, TFC_COUNTRY_CODE, TFC_PROVIDER, TFC_API_KEY, TFC_API_SECRET) "
            "VALUES (2, 'MX', 'MEXICO', 'pac_plain_KEY5555', 'plainsecret')")
    server.migrate_fiscal_keys_encryption()
    row = query("SELECT TFC_API_KEY, TFC_API_SECRET FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=2")[0]
    assert is_encrypted(row['TFC_API_KEY']) and is_encrypted(row['TFC_API_SECRET'])
    assert decrypt(row['TFC_API_KEY']) == 'pac_plain_KEY5555'
    a2 = _tok(client, 'admin2', 'admin123')
    cfg = client.get('/api/fiscal/config', headers=_h(a2)).get_json()['config']
    assert cfg['TFC_API_KEY'] == '****5555'
    # y el uso interno recibe la llave descifrada
    assert server._fiscal_config_row(2)['TFC_API_KEY'] == 'pac_plain_KEY5555'
