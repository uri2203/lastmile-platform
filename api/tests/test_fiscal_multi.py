"""Tests for multi-country fiscal + payment endpoints."""
import pytest
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from server import app


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


@pytest.fixture
def auth_token(client):
    r = client.post('/api/auth/login', json={'user': 'admin', 'pass': 'admin123'})
    return r.get_json().get('token', '')


@pytest.fixture(autouse=True, scope='module')
def _pais_fiscal_intacto():
    """Estas pruebas cambian el pais fiscal de la empresa demo (MX -> BR...).
    El pais decide el idioma por defecto de la empresa (BR -> portugues), asi
    que se deja como estaba para no cambiarle el idioma a las demas pruebas."""
    from db import query, execute
    try:
        antes = query("SELECT * FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=1")
    except Exception:
        antes = None
    yield
    if antes is None:
        return
    execute("DELETE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=1")
    for fila in antes:
        cols = [c for c in fila.keys() if c.upper() != 'TFC_ID']
        execute("INSERT INTO TENANT_FISCAL_CONFIG (%s) VALUES (%s)" % (', '.join(cols), ', '.join('?' * len(cols))),
                [fila[c] for c in cols])


def auth_header(token):
    return {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}


# ===== FISCAL ENDPOINTS =====

class TestFiscalCountries:
    def test_get_countries(self, client, auth_token):
        r = client.get('/api/fiscal/countries', headers=auth_header(auth_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        # Los 8 de Latinoamerica mas los paises del lanzamiento mundial con factura
        # electronica obligatoria, declarados como "sistema local" (no disponibles).
        assert len(d['data']) >= 8
        codes = [c['code'] for c in d['data']]
        for cc in ('IT', 'IN', 'SA', 'KR', 'ES', 'FR', 'BE', 'PT'):
            fila = next(c for c in d['data'] if c['code'] == cc)
            assert fila['disponible'] is False and fila['sistema_local']
        assert 'MX' in codes
        assert 'BR' in codes
        assert 'CO' in codes
        assert 'AR' in codes
        assert 'CL' in codes
        assert 'PE' in codes
        assert 'UY' in codes
        assert 'EC' in codes


class TestFiscalProviders:
    def test_get_providers(self, client, auth_token):
        r = client.get('/api/fiscal/providers', headers=auth_header(auth_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        assert len(d['data']) >= 8
        for p in d['data']:
            assert 'code' in p
            assert 'currency' in p
            assert 'provider' in p


class TestFiscalConfig:
    def test_get_config_empty(self, client, auth_token):
        r = client.get('/api/fiscal/config', headers=auth_header(auth_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True

    def test_put_config(self, client, auth_token):
        r = client.put('/api/fiscal/config', headers=auth_header(auth_token),
                       json={'country_code': 'MX', 'api_key': 'test_key_123'})
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True

    def test_get_config_after_put(self, client, auth_token):
        client.put('/api/fiscal/config', headers=auth_header(auth_token),
                   json={'country_code': 'BR', 'api_key': 'br_test'})
        r = client.get('/api/fiscal/config', headers=auth_header(auth_token))
        d = r.get_json()
        assert d['success'] is True
        assert d['config'] is not None
        assert d['config']['TFC_COUNTRY_CODE'] == 'BR'


class _Resp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data or {}
        self.text = ''
        self.content = b''

    def json(self):
        return self._data


class TestFiscalTestConnection:
    """test-connection hace una llamada REAL de verificacion (aqui mockeada) y
    reporta la verdad; los paises sin integracion confirmada dicen que no estan
    implementados (antes respondian exito con la key 'test' sin llamar a nadie)."""

    def test_test_connection_mx(self, client, auth_token, monkeypatch):
        import requests
        llamadas = []

        def fake_request(method, url, headers=None, **kw):
            llamadas.append((method, url, headers.get('Authorization')))
            return _Resp(200, {'legal': {'legal_name': 'EMPRESA DEMO'}})
        monkeypatch.setattr(requests, 'request', fake_request)
        r = client.post('/api/fiscal/test-connection', headers=auth_header(auth_token),
                        json={'country_code': 'MX', 'api_key': 'sk_test_abc'})
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        assert d['provider'] == 'MexicoProvider'
        assert llamadas and llamadas[0][1] == 'https://www.facturapi.io/v2/organizations/me'
        assert llamadas[0][2] == 'Bearer sk_test_abc'

    def test_test_connection_mx_llave_rechazada(self, client, auth_token, monkeypatch):
        import requests
        monkeypatch.setattr(requests, 'request', lambda *a, **k: _Resp(401, {'message': 'Unauthorized'}))
        # El panel manda el idioma de su pantalla (X-Lang); sin el, la API contesta
        # en el idioma de la empresa, que aqui puede ser el de otro pais fiscal.
        r = client.post('/api/fiscal/test-connection', headers=dict(auth_header(auth_token), **{'X-Lang': 'es'}),
                        json={'country_code': 'MX', 'api_key': 'sk_live_mala'})
        d = r.get_json()
        assert d['success'] is False
        assert 'rechazo' in d['error']
        r = client.post('/api/fiscal/test-connection', headers=dict(auth_header(auth_token), **{'X-Lang': 'pt'}),
                        json={'country_code': 'MX', 'api_key': 'sk_live_mala'})
        assert r.get_json()['error'] == 'A FacturAPI rejeitou a chave (não autorizada)'

    def test_test_connection_sin_llave_no_finge(self, client, auth_token):
        r = client.post('/api/fiscal/test-connection', headers=auth_header(auth_token),
                        json={'country_code': 'AR'})
        assert r.status_code == 200
        assert r.get_json()['success'] is False

    def test_test_connection_br(self, client, auth_token, monkeypatch):
        import requests
        monkeypatch.setattr(requests, 'get', lambda *a, **k: _Resp(200))
        r = client.post('/api/fiscal/test-connection', headers=auth_header(auth_token),
                        json={'country_code': 'BR', 'api_key': 'br_key'})
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        assert d['provider'] == 'BrazilProvider'

    def test_test_connection_all_countries(self, client, auth_token, monkeypatch):
        import requests
        monkeypatch.setattr(requests, 'get', lambda *a, **k: _Resp(200))
        monkeypatch.setattr(requests, 'request', lambda *a, **k: _Resp(200, {}))
        for cc in ['MX', 'BR', 'AR']:
            r = client.post('/api/fiscal/test-connection', headers=auth_header(auth_token),
                            json={'country_code': cc, 'api_key': 'k_' + cc})
            assert r.status_code == 200
            assert r.get_json()['success'] is True, cc
        for cc in ['CO', 'CL', 'PE', 'UY', 'EC']:
            r = client.post('/api/fiscal/test-connection', headers=auth_header(auth_token),
                            json={'country_code': cc, 'api_key': 'k_' + cc})
            assert r.status_code == 200
            d = r.get_json()
            assert d['success'] is False, cc
            assert d['implementado'] is False


class TestFiscalEmit:
    def test_emit_no_config(self, client, auth_token):
        r = client.post('/api/fiscal/emit', headers=auth_header(auth_token),
                        json={'test': True})
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is False


class TestFiscalCancel:
    def test_cancel_no_config(self, client, auth_token):
        r = client.post('/api/fiscal/cancel', headers=auth_header(auth_token),
                        json={'document_id': 'test', 'reason': 'test'})
        assert r.status_code == 200


# ===== PAYMENT ENDPOINTS =====
# PAYMENT_METHODS_COUNTRY se llena via /api/system/migrate (ver TestMigration
# mas abajo). Estas clases corren antes en el archivo, asi que se asegura la
# migracion aqui tambien -- es idempotente (ON CONFLICT DO NOTHING).

@pytest.fixture(autouse=True, scope='module')
def _ensure_payment_methods_seeded():
    app.config['TESTING'] = True
    with app.test_client() as c:
        from create_superadmin import create_or_update_superadmin
        create_or_update_superadmin('superadmin', 'super123')
        rs = c.post('/api/auth/login', json={'user': 'superadmin', 'pass': 'super123'})
        sa_token = rs.get_json().get('token', '')
        c.post('/api/system/migrate', headers=auth_header(sa_token))


class TestPaymentCountries:
    def test_get_payment_countries(self, client, auth_token):
        r = client.get('/api/payment/countries', headers=auth_header(auth_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        assert 'MX' in d['data']
        assert 'BR' in d['data']


class TestPaymentMethods:
    def test_get_methods_mx(self, client, auth_token):
        r = client.get('/api/payment/methods/MX', headers=auth_header(auth_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        assert len(d['data']) >= 1

    def test_get_methods_br(self, client, auth_token):
        r = client.get('/api/payment/methods/BR', headers=auth_header(auth_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True

    def test_get_methods_all(self, client, auth_token):
        for cc in ['MX', 'BR', 'CO', 'AR', 'CL', 'PE', 'UY', 'EC']:
            r = client.get(f'/api/payment/methods/{cc}', headers=auth_header(auth_token))
            assert r.status_code == 200
            assert r.get_json()['success'] is True


# ===== WEBHOOK ENDPOINTS (PUBLIC) =====

class TestWebhooks:
    def test_stripe_webhook_raw(self, client):
        r = client.post('/api/webhooks/stripe',
                        data='{"type":"test","data":{}}',
                        content_type='application/json')
        assert r.status_code == 200
        assert r.get_json()['received'] is True

    def test_mp_webhook(self, client):
        r = client.post('/api/webhooks/mercadopago',
                        json={'action': 'payment.created', 'resource': '/v1/payments/123'})
        assert r.status_code == 200
        assert r.get_json()['received'] is True

    def test_stripe_webhook_invalid(self, client):
        r = client.post('/api/webhooks/stripe',
                        data='not json',
                        content_type='text/plain')
        assert r.status_code == 400

    def test_mp_webhook_empty(self, client):
        r = client.post('/api/webhooks/mercadopago', json={})
        assert r.status_code == 200


# ===== MIGRATION =====

class TestMigration:
    def test_migrate(self, client, auth_token):
        # /api/system/migrate es exclusivo de superadmin (DDL global)
        from create_superadmin import create_or_update_superadmin
        create_or_update_superadmin('superadmin', 'super123')
        rs = client.post('/api/auth/login', json={'user': 'superadmin', 'pass': 'super123'})
        sa_token = rs.get_json().get('token', '')
        r = client.post('/api/system/migrate', headers=auth_header(sa_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        assert d['ddl_ok'] >= 6
        assert d['payment_methods'] >= 20


# ===== STATIC FILES =====

class TestStaticFiles:
    def test_i18n_es(self, client):
        r = client.get('/i18n/es.json')
        assert r.status_code == 200
        d = r.get_json()
        assert 'app_name' in d
        assert 'fiscal' in d

    def test_i18n_en(self, client):
        r = client.get('/i18n/en.json')
        assert r.status_code == 200
        d = r.get_json()
        assert 'app_name' in d

    def test_i18n_pt(self, client):
        r = client.get('/i18n/pt.json')
        assert r.status_code == 200

    def test_i18n_js(self, client):
        r = client.get('/js/i18n.js')
        assert r.status_code == 200
        assert 'I18n' in r.data.decode()

    def test_fiscal_settings(self, client):
        r = client.get('/fiscal-settings.html')
        assert r.status_code == 200
        assert b'Fiscal' in r.data

    def test_fiscal_onboarding(self, client):
        r = client.get('/fiscal-onboarding.html')
        assert r.status_code == 200
        assert b'Onboarding' in r.data or b'Fiscal' in r.data

    def test_panel_admin(self, client):
        r = client.get('/panel-admin.html')
        assert r.status_code == 200
        assert b'Last Mile' in r.data


# ===== ANALYTICS =====

class TestMultiCountryAnalytics:
    def test_analytics_requires_auth(self, client):
        r = client.get('/api/analytics/multi-country')
        assert r.status_code == 401

    def test_analytics_ok(self, client, auth_token):
        r = client.get('/api/analytics/multi-country', headers=auth_header(auth_token))
        assert r.status_code == 200
        d = r.get_json()
        assert d['success'] is True
        assert 'countries_supported' in d['data']
        assert 'MX' in d['data']['countries_supported']
        # El soporte crecio de las 8 LATAM originales a ~30 paises; se valida
        # el minimo original en vez de un conteo exacto que se rompe cada vez
        # que se agrega un pais nuevo.
        assert len(d['data']['countries_supported']) >= 8

    def test_analytics_has_currencies(self, client, auth_token):
        r = client.get('/api/analytics/multi-country', headers=auth_header(auth_token))
        d = r.get_json()
        assert 'currencies' in d['data']
        assert d['data']['currencies']['MX'] == 'mxn'
        assert d['data']['currencies']['BR'] == 'brl'

    def test_analytics_has_fiscal_configured(self, client, auth_token):
        r = client.get('/api/analytics/multi-country', headers=auth_header(auth_token))
        d = r.get_json()
        assert 'fiscal_configured' in d['data']
        assert isinstance(d['data']['fiscal_configured'], list)

    def test_analytics_tenant_solo_ve_sus_numeros(self, client, auth_token):
        # Un admin de tenant recibe SOLO los numeros de su empresa: nada del
        # agregado global de la plataforma.
        from db import query
        r = client.get('/api/analytics/multi-country', headers=auth_header(auth_token))
        d = r.get_json()['data']
        assert d['scope'] == 'tenant'
        assert d['total_tenants'] == 1
        propios = query("SELECT COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID=1")[0]['N']
        assert d['total_orders'] == propios
        assert all(x['tenants'] <= 1 for x in d['fiscal_configured'])

    def test_analytics_global_solo_superadmin(self, client):
        from db import query
        from create_superadmin import create_or_update_superadmin
        create_or_update_superadmin('superadmin', 'super123')
        t = client.post('/api/auth/login', json={'user': 'superadmin', 'pass': 'super123'}).get_json()['token']
        d = client.get('/api/analytics/multi-country', headers=auth_header(t)).get_json()['data']
        assert d['scope'] == 'global'
        assert d['total_tenants'] == query("SELECT COUNT(*) AS N FROM EMPRESAS")[0]['N']

    def test_analytics_cerrado_a_chofer_y_cliente(self, client):
        for u, p in (('chofer1', 'chof123'), ('cliente1', 'clie123')):
            t = client.post('/api/auth/login', json={'user': u, 'pass': p}).get_json()['token']
            assert client.get('/api/analytics/multi-country', headers=auth_header(t)).status_code == 403

    def test_analytics_has_payment_methods(self, client, auth_token):
        r = client.get('/api/analytics/multi-country', headers=auth_header(auth_token))
        d = r.get_json()
        assert 'payment_methods' in d['data']
        assert isinstance(d['data']['payment_methods'], list)


# ===== I18N PANELS =====

class TestI18nPanels:
    def test_panel_chofer_has_i18n(self, client):
        r = client.get('/panel-chofer.html')
        assert r.status_code == 200
        assert b'i18n.js' in r.data

    def test_panel_cliente_has_i18n(self, client):
        r = client.get('/panel-cliente.html')
        assert r.status_code == 200
        assert b'i18n.js' in r.data

    def test_panel_operacion_has_i18n(self, client):
        r = client.get('/panel-operacion.html')
        assert r.status_code == 200
        assert b'i18n.js' in r.data

    def test_panel_tenant_has_i18n(self, client):
        r = client.get('/panel-tenant.html')
        assert r.status_code == 200
        assert b'i18n.js' in r.data

    def test_panel_saas_has_i18n(self, client):
        r = client.get('/panel-saas.html')
        assert r.status_code == 200
        assert b'i18n.js' in r.data

    def test_i18n_has_panel_keys(self, client):
        r = client.get('/i18n/es.json')
        d = r.get_json()
        assert 'operacion' in d
        assert 'chofer' in d
        assert 'cliente' in d
        assert 'tenant' in d
        assert 'saas' in d

    def test_i18n_en_has_panel_keys(self, client):
        r = client.get('/i18n/en.json')
        d = r.get_json()
        assert 'operacion' in d
        assert 'chofer' in d
        assert 'cliente' in d

    def test_i18n_pt_has_panel_keys(self, client):
        r = client.get('/i18n/pt.json')
        d = r.get_json()
        assert 'operacion' in d
        assert 'chofer' in d
        assert 'cliente' in d

    def test_lang_select_in_chofer(self, client):
        r = client.get('/panel-chofer.html')
        assert b'lang-select' in r.data

    def test_lang_select_in_cliente(self, client):
        r = client.get('/panel-cliente.html')
        assert b'lang-select' in r.data

    def test_lang_select_in_operacion(self, client):
        r = client.get('/panel-operacion.html')
        assert b'lang-select' in r.data


# ===== PWA =====

class TestPWA:
    def test_manifest(self, client):
        r = client.get('/manifest.json')
        assert r.status_code == 200
        d = r.get_json()
        assert d['name'] == 'Last Mile Delivery'
        assert d['display'] == 'standalone'

    def test_service_worker(self, client):
        r = client.get('/sw.js')
        assert r.status_code == 200
        assert b'sync' in r.data
        assert b'push' in r.data
        assert b'indexedDB' in r.data


# ===== NOTIFICATION MULTI-LANG =====

class TestNotificationMultiLang:
    def test_templates_exist(self):
        from notification_service import TEMPLATES_I18N
        assert 'pedido_creado' in TEMPLATES_I18N
        assert 'pedido_entregado' in TEMPLATES_I18N
        assert 'pago_recibido' in TEMPLATES_I18N

    def test_templates_have_3_languages(self):
        from notification_service import TEMPLATES_I18N
        for key, langs in TEMPLATES_I18N.items():
            assert 'es' in langs, f'{key} missing es'
            assert 'en' in langs, f'{key} missing en'
            assert 'pt' in langs, f'{key} missing pt'

    def test_templates_have_required_fields(self):
        from notification_service import TEMPLATES_I18N
        for key, langs in TEMPLATES_I18N.items():
            for lang, tmpl in langs.items():
                assert 'email_subject' in tmpl, f'{key}/{lang} missing email_subject'
                assert 'email_html' in tmpl, f'{key}/{lang} missing email_html'
                assert 'sms' in tmpl, f'{key}/{lang} missing sms'

    def test_country_lang_mapping(self):
        from notification_service import COUNTRY_LANG
        assert COUNTRY_LANG['MX'] == 'es'
        assert COUNTRY_LANG['BR'] == 'pt'
        assert COUNTRY_LANG['CO'] == 'es'

    def test_notification_service_has_get_tenant_lang(self):
        from notification_service import NotificationService
        ns = NotificationService()
        assert hasattr(ns, '_get_tenant_lang')
