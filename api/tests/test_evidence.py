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

    # El chofer debe ser el dueno real del pedido: con la regla de propiedad un
    # chofer solo mueve pedidos asignados a su perfil o PENDIENTES sin asignar
    # (un EN_RUTA sin chofer, que el seed aleatorio genera, se rechaza con 403).
    # Se arma un pedido EN_RUTA asignado a chofer1 y con pago no en efectivo para
    # que la prueba verifique solo la evidencia (sin COBRO_REQUERIDO).
    # El perfil se liga por la via de la app (email exacto, perezoso en el primer
    # uso): una llamada de chofer lo deja ligado por CHO_USU_ID.
    assert c.get('/api/chofer/stats', headers=h).status_code == 200
    usu = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO='chofer1' AND USU_EMP_ID=1")
    assert usu, 'chofer1 no existe en EMP_ID=1'
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=1 ORDER BY CHO_ID", [usu[0]['USU_ID']])
    assert cho, 'chofer1 no tiene perfil CHOFERES ligado'
    cho_id = cho[0]['CHO_ID']

    ped = query("SELECT PED_ID, PED_ESTADO, CHO_ID, PED_FORMA_PAGO FROM PEDIDOS "
                "WHERE EMP_ID=1 ORDER BY PED_ID LIMIT 1")
    if not ped:
        pytest.skip('sin pedidos en EMP_ID=1')
    orig = ped[0]
    ped_id = orig['PED_ID']
    execute("UPDATE PEDIDOS SET PED_ESTADO='EN_RUTA', CHO_ID=?, PED_FORMA_PAGO='TARJETA' WHERE PED_ID=?",
            [cho_id, ped_id])

    try:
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
    finally:
        # rollback del pedido para no ensuciar otros tests
        execute("UPDATE PEDIDOS SET PED_ESTADO=?, CHO_ID=?, PED_FORMA_PAGO=? WHERE PED_ID=?",
                [orig['PED_ESTADO'], orig['CHO_ID'], orig['PED_FORMA_PAGO'], ped_id])
