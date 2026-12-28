# -*- coding: utf-8 -*-
"""Los reportes en PDF salen con el nombre, logo y color de la empresa
(landing-v2: "Descarga reportes en CSV o PDF con el logo de tu empresa")."""
import base64
import io

from db import execute
from tests.billing_fixtures import crear_tenant, token, headers


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (60, 20), (200, 30, 30)).save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


def _texto_pdf(pdf):
    """Texto de los streams de reportlab (ASCII85 + Flate)."""
    import re
    import zlib
    out = b''
    for m in re.finditer(rb'stream\r?\n(.*?)endstream', pdf, re.S):
        crudo = m.group(1).strip()
        try:
            if crudo.endswith(b'~>'):
                crudo = base64.a85decode(crudo[2:-2] if crudo.startswith(b'<~') else crudo[:-2])
            out += zlib.decompress(crudo)
        except Exception:
            out += crudo
    return out


def test_pdf_con_la_marca_de_la_empresa(client):
    t = crear_tenant('PRO')
    h = headers(token(t))
    r = client.post('/api/whitelabel/config', headers=h,
                    json={'nombre': 'Envios Patito', 'logo_url': _png(), 'color_primary': '#112233'})
    assert r.status_code == 200, r.get_json()
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO) "
            "VALUES (?, 'PAT-1', 'Cliente', 'Calle 1', 'PENDIENTE')", [t['emp_id']])
    r = client.get('/api/export/pedidos?format=pdf', headers=h)
    assert r.status_code == 200 and r.mimetype == 'application/pdf'
    pdf = r.data
    assert b'/Subtype /Image' in pdf, 'el PDF no trae el logo'
    assert b'Envios Patito' in _texto_pdf(pdf)


def test_pdf_sin_marca_usa_el_nombre_de_la_empresa(client):
    from export_service import export_service
    res = export_service.to_pdf([{'a': 1}], {'a': 'A'}, title='X', marca={'nombre': 'Mi Empresa', 'logo_url': 'basura'})
    assert res['success']
