"""Tests de evidencia fotografica desde la app movil (base64 -> storage)."""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)


def test_upload_ignora_uris_locales():
    from mobile_api import _upload_evidence_photos
    with mock.patch('storage_service.upload_evidencia') as up:
        urls = _upload_evidence_photos(['file:///data/user/0/photo.jpg'], 1, 99)
    assert urls == []
    assert not up.called


def test_upload_envia_base64_a_storage():
    from mobile_api import _upload_evidence_photos
    fake_b64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
    with mock.patch('storage_service.upload_evidencia', return_value='https://x/img1.jpg') as up:
        urls = _upload_evidence_photos([f'data:image/png;base64,{fake_b64}'], 1, 99)
    assert urls == ['https://x/img1.jpg']
    assert up.called
    args = up.call_args[0]
    assert args[1] == 'image/png'
    assert args[2] == 1
    assert args[3] == 99


def test_upload_respeta_tope_de_seis():
    from mobile_api import _upload_evidence_photos
    foto = 'data:image/jpeg;base64,' + 'A' * 200
    with mock.patch('storage_service.upload_evidencia') as up:
        up.return_value = 'https://x/f.jpg'
        urls = _upload_evidence_photos([foto] * 10, 1, 99)
    assert len(urls) == 6
    assert up.call_count == 6


def test_status_entregado_registra_urls_en_historial():
    """Flujo integral: PUT status con base64 deja URL en historial."""
    from server import app, limiter
    from db import query, execute
    app.config['TESTING'] = True
    limiter.enabled = False
    c = app.test_client()
    r = c.post('/api/auth/login', json={'user': 'chofer1', 'pass': 'chof123'})
    if r.status_code != 200:
        pytest.skip('chofer1 no logueable')
    tok = r.get_json()['token']
    h = {'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}

    # Pedido sin chofer asignado: chofer1 puede tomarlo y entregarlo
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 AND PED_ESTADO IN ('PENDIENTE','EN_RUTA') AND (CHO_ID IS NULL OR CHO_ID=0) LIMIT 1")
    if not ped:
        pytest.skip('sin pedidos sin asignar')
    ped_id = ped[0]['PED_ID']

    foto = 'data:image/jpeg;base64,' + 'A' * 200
    with mock.patch('storage_service.upload_evidencia', return_value='https://x/evid.jpg'):
        resp = c.put(f'/api/deliveries/{ped_id}/status',
                     headers=h, json={'status': 'ENTREGADO', 'evidence_photos': [foto]})
    assert resp.status_code == 200, resp.get_data(as_text=True)

    hist = query(
        "SELECT HIS_OBSERVACIONES FROM PEDIDO_HISTORIAL WHERE PED_ID=? ORDER BY HIS_ID DESC LIMIT 1",
        [ped_id],
    )
    assert hist and 'https://x/evid.jpg' in (hist[0].get('HIS_OBSERVACIONES') or '')
    # rollback del cambio de estado para no ensuciar otros tests
    execute("UPDATE PEDIDOS SET PED_ESTADO='PENDIENTE', CHO_ID=NULL WHERE PED_ID=?", [ped_id])
