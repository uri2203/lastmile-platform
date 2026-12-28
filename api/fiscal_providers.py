"""Multi-Country Fiscal Providers - 8 paises integrados o declarados (MX, BR, CO, AR, CL, PE, UY, EC) mas los
paises del lanzamiento mundial con factura electronica obligatoria, declarados como "sistema local"."""
import logging
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, List

logger = logging.getLogger('lastmile.fiscal')


class FiscalProvider(ABC):
    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.api_key = config.get('api_key', '')
        self.base_url = config.get('base_url', '')
        self.enabled = bool(self.api_key)

    @abstractmethod
    def emit_invoice(self, data): pass
    @abstractmethod
    def cancel_invoice(self, doc_id, reason): pass
    @abstractmethod
    def get_document_status(self, doc_id): pass

    # Endpoint de la API del proveedor que se usa para verificar la llave.
    VERIFY_PATH = None
    # False = la integracion no esta confirmada contra la API real del proveedor.
    DISPONIBLE = True

    def test_connection(self):
        """Verifica la llave con una llamada REAL al proveedor y reporta la verdad."""
        name = self.__class__.__name__
        if not self.DISPONIBLE:
            return no_disponible(self.COUNTRY_CODE, name)
        if not self.enabled:
            return {'success': False, 'provider': name, 'error': 'Falta la API key del proveedor fiscal'}
        try:
            import requests
            r = requests.get(f'{self.base_url}{self.VERIFY_PATH or ""}',
                             headers={'Authorization': f'Bearer {self.api_key}'}, timeout=15)
        except Exception as e:
            logger.warning(f'[FISCAL] test_connection {name}: {e}')
            return {'success': False, 'provider': name, 'error': 'No se pudo conectar con el proveedor fiscal'}
        if r.status_code == 200:
            return {'success': True, 'provider': name, 'message': 'Conexion verificada con el proveedor'}
        if r.status_code in (401, 403):
            return {'success': False, 'provider': name, 'error': 'El proveedor rechazo la llave (no autorizada)'}
        return {'success': False, 'provider': name, 'error': f'El proveedor respondio HTTP {r.status_code}'}


def no_disponible(cc, provider_name):
    return {'success': False, 'provider': provider_name, 'implementado': False, 'no_disponible': True,
            'error': f'La facturacion electronica de {cc} no esta disponible todavia: la integracion con '
                     f'su proveedor no ha sido verificada contra su API real'}


class ProveedorNoDisponible(FiscalProvider):
    """Paises cuya API de proveedor no se pudo confirmar. No se borran: se dejan
    declarados y responden con honestidad que aun no estan implementados."""
    DISPONIBLE = False

    def emit_invoice(self, d):
        return no_disponible(self.COUNTRY_CODE, self.__class__.__name__)

    def cancel_invoice(self, did, reason):
        return no_disponible(self.COUNTRY_CODE, self.__class__.__name__)

    def get_document_status(self, did):
        return no_disponible(self.COUNTRY_CODE, self.__class__.__name__)


class MexicoProvider(FiscalProvider):
    """CFDI 4.0 via FacturAPI v2 (mismo cliente que cfdi_service)."""
    COUNTRY_CODE = 'MX'
    CURRENCY = 'MXN'

    def __init__(self, c):
        super().__init__(c)
        from cfdi_service import FACTURAPI_BASE
        self.base_url = (c.get('base_url') or FACTURAPI_BASE).rstrip('/')

    def _client(self):
        from cfdi_service import FacturapiClient
        return FacturapiClient(self.api_key, self.base_url)

    def emit_invoice(self, d):
        if not self.enabled:
            return {'success': False, 'error': 'Not configured'}
        from cfdi_service import FacturapiError
        try:
            dd = self._client().create_invoice(d)
            return {'success': True, 'document_id': dd.get('id'), 'uuid': dd.get('uuid'), 'status': dd.get('status')}
        except FacturapiError as e:
            return {'success': False, 'error': e.message[:300]}

    def cancel_invoice(self, did, reason):
        if not self.enabled:
            return {'success': False, 'error': 'Not configured'}
        from cfdi_service import FacturapiError, MOTIVOS_CANCELACION
        motivo = str(reason or '').strip()
        sustitucion = None
        if isinstance(reason, dict):
            motivo, sustitucion = str(reason.get('motive') or ''), reason.get('substitution')
        if motivo.isdigit():
            motivo = motivo.zfill(2)
        if motivo not in MOTIVOS_CANCELACION:
            return {'success': False, 'error': 'Motivo de cancelacion SAT invalido (01, 02, 03 o 04)'}
        try:
            dd = self._client().cancel_invoice(did, motivo, sustitucion)
            return {'success': True, 'status': dd.get('status'), 'cancellation_status': dd.get('cancellation_status')}
        except FacturapiError as e:
            return {'success': False, 'error': e.message[:300]}

    def get_document_status(self, did):
        if not self.enabled:
            return {'success': False, 'error': 'Not configured'}
        from cfdi_service import FacturapiError
        try:
            dd = self._client().get_invoice(did)
            return {'success': True, 'status': dd.get('status'), 'cancellation_status': dd.get('cancellation_status')}
        except FacturapiError as e:
            return {'success': False, 'error': e.message[:300]}

    def test_connection(self):
        if not self.enabled:
            return {'success': False, 'provider': 'MexicoProvider', 'error': 'Falta la API key de FacturAPI'}
        v = self._client().verify()
        out = {'success': v['success'], 'provider': 'MexicoProvider', 'mode': v.get('mode')}
        out['message' if v['success'] else 'error'] = v['message']
        if v.get('organizacion'):
            out['organizacion'] = v['organizacion']
        return out


class BrazilProvider(FiscalProvider):
    VERIFY_PATH = '/companies'
    COUNTRY_CODE = 'BR'
    CURRENCY = 'BRL'
    def __init__(self, c):
        super().__init__(c)
        self.base_url = c.get('base_url', 'https://api.nfe.io/v1')
    def emit_invoice(self, d):
        if not self.enabled: return {'success': False, 'error': 'Not configured'}
        try:
            import requests
            r = requests.post(f'{self.base_url}/nfe', headers={'Authorization': f'Bearer {self.api_key}', 'Content-Type': 'application/json'}, json=d, timeout=30)
            if r.status_code in (200, 201): dd = r.json(); return {'success': True, 'document_id': dd.get('id'), 'chave': dd.get('chave')}
            return {'success': False, 'error': f'HTTP {r.status_code}'}
        except Exception as e: return {'success': False, 'error': 'Error de proveedor fiscal'}
    def cancel_invoice(self, did, reason):
        if not self.enabled: return {'success': False, 'error': 'Not configured'}
        try:
            import requests
            r = requests.delete(f'{self.base_url}/nfe/{did}', headers={'Authorization': f'Bearer {self.api_key}'}, timeout=30)
            return {'success': r.status_code in (200, 204)}
        except Exception as e: return {'success': False, 'error': 'Error de proveedor fiscal'}
    def get_document_status(self, did):
        if not self.enabled: return {'success': False, 'error': 'Not configured'}
        try:
            import requests
            r = requests.get(f'{self.base_url}/nfe/{did}', headers={'Authorization': f'Bearer {self.api_key}'}, timeout=15)
            if r.status_code == 200: return {'success': True, 'status': r.json().get('status')}
            return {'success': False, 'error': f'HTTP {r.status_code}'}
        except Exception as e: return {'success': False, 'error': 'Error de proveedor fiscal'}


class ColombiaProvider(ProveedorNoDisponible):
    # Pendiente: la URL anterior (https://api.dian.gov.co/v1) no corresponde a una API publica confirmada
    # del proveedor; se conecta cuando se contrate y verifique un PAC/proveedor real.
    COUNTRY_CODE = 'CO'
    CURRENCY = 'COP'

    def __init__(self, c):
        super().__init__(c)
        self.base_url = c.get('base_url') or ''

class ArgentinaProvider(FiscalProvider):
    VERIFY_PATH = '/invoices?limit=1'
    COUNTRY_CODE = 'AR'
    CURRENCY = 'ARS'
    def __init__(self, c):
        super().__init__(c)
        self.base_url = c.get('base_url', 'https://api.fiscalapi.com/v1')
    def emit_invoice(self, d):
        if not self.enabled: return {'success': False, 'error': 'Not configured'}
        try:
            import requests
            r = requests.post(f'{self.base_url}/invoices', headers={'Authorization': f'Bearer {self.api_key}', 'Content-Type': 'application/json'}, json=d, timeout=30)
            if r.status_code in (200, 201): dd = r.json(); return {'success': True, 'document_id': dd.get('id'), 'cae': dd.get('cae')}
            return {'success': False, 'error': f'HTTP {r.status_code}'}
        except Exception as e: return {'success': False, 'error': 'Error de proveedor fiscal'}
    def cancel_invoice(self, did, reason): return {'success': False, 'error': 'Not supported'}
    def get_document_status(self, did):
        if not self.enabled: return {'success': False, 'error': 'Not configured'}
        try:
            import requests
            r = requests.get(f'{self.base_url}/invoices/{did}', headers={'Authorization': f'Bearer {self.api_key}'}, timeout=15)
            if r.status_code == 200: return {'success': True, 'status': r.json().get('status')}
            return {'success': False, 'error': f'HTTP {r.status_code}'}
        except Exception as e: return {'success': False, 'error': 'Error de proveedor fiscal'}


class ChileProvider(ProveedorNoDisponible):
    # Pendiente: la URL anterior (https://api.sii.cl/v1) no corresponde a una API publica confirmada
    # del proveedor; se conecta cuando se contrate y verifique un PAC/proveedor real.
    COUNTRY_CODE = 'CL'
    CURRENCY = 'CLP'

    def __init__(self, c):
        super().__init__(c)
        self.base_url = c.get('base_url') or ''

class PeruProvider(ProveedorNoDisponible):
    # Pendiente: la URL anterior (https://api.sunat.gob.pe/v1) no corresponde a una API publica confirmada
    # del proveedor; se conecta cuando se contrate y verifique un PAC/proveedor real.
    COUNTRY_CODE = 'PE'
    CURRENCY = 'PEN'

    def __init__(self, c):
        super().__init__(c)
        self.base_url = c.get('base_url') or ''

class UruguayProvider(ProveedorNoDisponible):
    # Pendiente: la URL anterior (https://api.dgi.gub.uy/v1) no corresponde a una API publica confirmada
    # del proveedor; se conecta cuando se contrate y verifique un PAC/proveedor real.
    COUNTRY_CODE = 'UY'
    CURRENCY = 'UYU'

    def __init__(self, c):
        super().__init__(c)
        self.base_url = c.get('base_url') or ''

class EcuadorProvider(ProveedorNoDisponible):
    # Pendiente: la URL anterior (https://api.sri.gob.ec/v1) no corresponde a una API publica confirmada
    # del proveedor; se conecta cuando se contrate y verifique un PAC/proveedor real.
    COUNTRY_CODE = 'EC'
    CURRENCY = 'USD'

    def __init__(self, c):
        super().__init__(c)
        self.base_url = c.get('base_url') or ''

def no_disponible_local(cc, provider_name, sistema):
    """Pais del lanzamiento mundial donde la factura electronica entre empresas es
    obligatoria y aun no hay integracion: se dice claro y se manda a su sistema local."""
    return {'success': False, 'provider': provider_name, 'implementado': False, 'no_disponible': True,
            'sistema_local': sistema,
            'error': f'La facturacion electronica de {cc} ({sistema}) no esta disponible todavia en Last Mile: '
                     f'por ahora emite la factura de ese pais con su sistema local'}


class ProveedorSistemaLocal(ProveedorNoDisponible):
    """Declarado con honestidad: la factura de este pais se emite con su sistema local."""
    SISTEMA = ''

    def _nd(self):
        return no_disponible_local(self.COUNTRY_CODE, self.__class__.__name__, self.SISTEMA)

    def emit_invoice(self, d):
        return self._nd()

    def cancel_invoice(self, did, reason):
        return self._nd()

    def get_document_status(self, did):
        return self._nd()

    def test_connection(self):
        return self._nd()


def _proveedores_sistema_local():
    """Una clase por pais con factura electronica obligatoria que aun no tiene
    proveedor integrado (Italia SdI, India IRP, Arabia Saudita ZATCA, Corea NTS,
    Espana, Francia, Belgica, Portugal, Taiwan, Egipto, EAU, Centroamerica...)."""
    from paises import PAISES
    out = {}
    for cc, d in PAISES.items():
        if d.get('factura_electronica') and cc not in ('MX', 'BR', 'CO', 'AR', 'CL', 'PE', 'UY', 'EC'):
            out[cc] = type('SistemaLocal%sProvider' % cc, (ProveedorSistemaLocal,),
                           {'COUNTRY_CODE': cc, 'CURRENCY': d['moneda'], 'SISTEMA': d['factura_electronica']})
    return out


class FiscalProviderRegistry:
    PROVIDERS = {
        'MX': MexicoProvider, 'BR': BrazilProvider, 'CO': ColombiaProvider,
        'AR': ArgentinaProvider, 'CL': ChileProvider, 'PE': PeruProvider,
        'UY': UruguayProvider, 'EC': EcuadorProvider
    }
    PROVIDERS.update(_proveedores_sistema_local())
    @classmethod
    def get_provider(cls, cc, config):
        pc = cls.PROVIDERS.get(cc)
        return pc(config) if pc else None
    @classmethod
    def get_available_countries(cls):
        return [{'code': c, 'provider': p.__name__, 'currency': p.CURRENCY, 'disponible': p.DISPONIBLE,
                 'sistema_local': getattr(p, 'SISTEMA', None) or None}
                for c, p in cls.PROVIDERS.items()]


class MultiCountryFiscalService:
    def __init__(self):
        self.providers = {}
    def configure_tenant(self, emp_id, cc, config):
        provider = FiscalProviderRegistry.get_provider(cc, config)
        if provider:
            self.providers[emp_id] = {'country': cc, 'provider': provider}
            return True
        return False
    def get_tenant_provider(self, emp_id):
        cfg = self.providers.get(emp_id)
        return cfg['provider'] if cfg else None
    def emit_invoice(self, emp_id, data):
        p = self.get_tenant_provider(emp_id)
        return p.emit_invoice(data) if p else {'success': False, 'error': 'No provider'}
    def cancel_invoice(self, emp_id, doc_id, reason):
        p = self.get_tenant_provider(emp_id)
        return p.cancel_invoice(doc_id, reason) if p else {'success': False, 'error': 'No provider'}
    def get_document_status(self, emp_id, doc_id):
        p = self.get_tenant_provider(emp_id)
        return p.get_document_status(doc_id) if p else {'success': False, 'error': 'No provider'}
    def get_available_countries(self):
        return FiscalProviderRegistry.get_available_countries()


def get_fiscal_service():
    if not hasattr(get_fiscal_service, '_instance'):
        get_fiscal_service._instance = MultiCountryFiscalService()
    return get_fiscal_service._instance
