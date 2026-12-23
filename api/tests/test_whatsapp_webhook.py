"""/api/whatsapp/webhook: firma de Twilio obligatoria y SID exacto."""
from db import execute, query

TOKEN = 'twilio_test_token_123'
SID_A = 'SM' + 'a' * 32
SID_B = 'SM' + 'b' * 32


def _post(client, form, sign=True, token=TOKEN):
    from twilio.request_validator import RequestValidator
    url = 'http://localhost/api/whatsapp/webhook'
    headers = {}
    if sign:
        headers['X-Twilio-Signature'] = RequestValidator(token).compute_signature(url, form)
    return client.post('/api/whatsapp/webhook', data=form, headers=headers)


def test_webhook_exige_firma_y_sid_exacto(client, _seed, monkeypatch):
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', TOKEN)
    execute("DELETE FROM SMS_ENVIADOS WHERE SMS_SID IN (?, ?)", [SID_A, SID_B])
    for sid in (SID_A, SID_B):
        execute("INSERT INTO SMS_ENVIADOS (EMP_ID, SMS_TELEFONO, SMS_PLATAFORMA, SMS_SID, SMS_ESTATUS) VALUES (1, '5550000000', 'WHATSAPP', ?, 'queued')", [sid])

    # sin firma o con firma de otro token: 403 y nada cambia
    assert _post(client, {'MessageSid': SID_A, 'MessageStatus': 'delivered'}, sign=False).status_code == 403
    assert _post(client, {'MessageSid': SID_A, 'MessageStatus': 'delivered'}, token='otro').status_code == 403
    # comodin LIKE: firmado pero no toca nada
    assert _post(client, {'MessageSid': '%', 'MessageStatus': 'failed'}).status_code == 200
    estados = {r['SMS_SID']: r['SMS_ESTATUS'] for r in query("SELECT SMS_SID, SMS_ESTATUS FROM SMS_ENVIADOS WHERE SMS_SID IN (?, ?)", [SID_A, SID_B])}
    assert estados == {SID_A: 'queued', SID_B: 'queued'}
    # recibo valido: solo esa fila
    assert _post(client, {'MessageSid': SID_A, 'MessageStatus': 'delivered'}).status_code == 200
    estados = {r['SMS_SID']: r['SMS_ESTATUS'] for r in query("SELECT SMS_SID, SMS_ESTATUS FROM SMS_ENVIADOS WHERE SMS_SID IN (?, ?)", [SID_A, SID_B])}
    assert estados == {SID_A: 'delivered', SID_B: 'queued'}


def test_webhook_sin_token_configurado_rechaza(client, _seed, monkeypatch):
    monkeypatch.delenv('TWILIO_AUTH_TOKEN', raising=False)
    assert _post(client, {'MessageSid': SID_A, 'MessageStatus': 'delivered'}).status_code == 403
