"""
LAST MILE DELIVERY - Export Service
CSV and PDF export with branded templates.
"""

import os
import csv
import io
import logging
from datetime import datetime

logger = logging.getLogger('lastmile.export')


class ExportService:
    def __init__(self):
        self.company_name = os.environ.get('COMPANY_NAME', 'Last Mile Delivery')
        self.company_logo = os.environ.get('COMPANY_LOGO', '')

    def to_csv(self, data, columns, filename=None):
        """Export data to CSV format."""
        if not data:
            return {'success': False, 'error': 'No data to export'}

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()

        for row in data:
            filtered_row = {col: row.get(col, '') for col in columns}
            writer.writerow(filtered_row)

        if not filename:
            filename = f'export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'

        return {
            'success': True,
            'content': output.getvalue(),
            'filename': filename,
            'content_type': 'text/csv'
        }

    @staticmethod
    def _logo_flowable(logo_url, Image):
        """Logo de la empresa para el PDF: data URI (lo que guarda Marca) o https."""
        import base64
        if not logo_url:
            return None
        datos = None
        try:
            if logo_url.startswith('data:image/'):
                datos = base64.b64decode(logo_url.split(',', 1)[1])
            elif logo_url.startswith('https://'):
                import requests
                r = requests.get(logo_url, timeout=3)
                if r.ok and r.headers.get('Content-Type', '').startswith('image/'):
                    datos = r.content
        except Exception as e:
            logger.info(f'logo del PDF omitido: {e}')
            return None
        if not datos or len(datos) > 2 * 1024 * 1024:
            return None
        try:
            # Se decodifica completa y se vuelve a guardar como PNG limpio: un
            # logo con el encabezado bien y los datos rotos pasaba getSize() y
            # tronaba despues en doc.build (500 en el reporte entero).
            from PIL import Image as _PIL
            with _PIL.open(io.BytesIO(datos)) as im:
                im.load()
                if im.mode not in ('RGB', 'RGBA'):
                    im = im.convert('RGBA')
                limpio = io.BytesIO()
                im.save(limpio, format='PNG')
            datos = limpio.getvalue()
        except Exception as e:
            logger.info(f'logo del PDF ilegible: {e}')
            return None
        try:
            from reportlab.lib.utils import ImageReader
            ancho, alto = ImageReader(io.BytesIO(datos)).getSize()
            escala = min(120.0 / max(ancho, 1), 40.0 / max(alto, 1), 1.0)
            img = Image(io.BytesIO(datos), width=ancho * escala, height=alto * escala)
            img.hAlign = 'LEFT'
            return img
        except Exception as e:
            logger.info(f'logo del PDF ilegible: {e}')
            return None

    def to_pdf(self, data, columns, title='Reporte', filename=None, totals=None, marca=None):
        """Export data to PDF format with branded header.

        marca: {'nombre', 'logo_url', 'color_primary'} de la empresa (Marca /
        white label). La web promete reportes "con el logo de tu empresa":
        antes salian siempre con el nombre de la plataforma y sin logo."""
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.lib.units import mm
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
            from reportlab.lib.enums import TA_CENTER, TA_RIGHT
        except ImportError:
            return {'success': False, 'error': 'reportlab not installed'}

        if not data:
            return {'success': False, 'error': 'No data to export'}

        if not filename:
            filename = f'export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.pdf'

        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4,
                                topMargin=30 * mm, bottomMargin=20 * mm,
                                leftMargin=15 * mm, rightMargin=15 * mm)

        elements = []
        styles = getSampleStyleSheet()
        marca = marca or {}
        nombre = marca.get('nombre') or self.company_name
        color = marca.get('color_primary') or '#6366f1'
        if not (isinstance(color, str) and len(color) == 7 and color.startswith('#')):
            color = '#6366f1'
        logo = self._logo_flowable(marca.get('logo_url') or self.company_logo, Image)
        if logo is not None:
            elements.append(logo)
            elements.append(Spacer(1, 6))

        # Title
        title_style = ParagraphStyle('CustomTitle', parent=styles['Title'],
                                     fontSize=16, spaceAfter=6)
        elements.append(Paragraph(title, title_style))

        # Subtitle
        subtitle_style = ParagraphStyle('Subtitle', parent=styles['Normal'],
                                        fontSize=10, textColor=colors.grey,
                                        spaceAfter=20)
        elements.append(Paragraph(
            f'{nombre} | {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            subtitle_style
        ))

        # Table data
        header = columns.values()
        table_data = [list(header)]

        for row in data:
            table_row = [str(row.get(col_key, '')) for col_key in columns.keys()]
            table_data.append(table_row)

        # Create table
        table = Table(table_data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(color)),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTSIZE', (0, 0), (-1, 0), 9),
            ('FONTSIZE', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
            ('TOPPADDING', (0, 0), (-1, 0), 10),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
            ('TOPPADDING', (0, 1), (-1, -1), 6),
            ('BACKGROUND', (0, 1), (-1, -1), colors.white),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8f9fc')]),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e2e5ed')),
            ('ALIGN', (-1, 0), (-1, -1), 'RIGHT'),
        ]))

        elements.append(table)

        # Totals
        if totals:
            elements.append(Spacer(1, 20))
            total_style = ParagraphStyle('Total', parent=styles['Normal'],
                                         fontSize=11, alignment=TA_RIGHT, spaceAfter=4)
            for label, value in totals.items():
                elements.append(Paragraph(f'<b>{label}:</b> {value}', total_style))

        # Footer
        elements.append(Spacer(1, 30))
        footer_style = ParagraphStyle('Footer', parent=styles['Normal'],
                                      fontSize=8, textColor=colors.grey,
                                      alignment=TA_CENTER)
        elements.append(Paragraph(
            f'{nombre} - {datetime.now().strftime("%d/%m/%Y %H:%M:%S")}',
            footer_style
        ))

        doc.build(elements)

        return {
            'success': True,
            'content': buffer.getvalue(),
            'filename': filename,
            'content_type': 'application/pdf'
        }


# Export configurations for each entity
EXPORT_CONFIGS = {
    'pedidos': {
        'title': 'Reporte de Pedidos',
        'columns': {
            'PED_ID': 'ID',
            'PED_NUMERO': 'Folio',
            'PED_CLIENTE_NOMBRE': 'Cliente',
            'PED_DESTINO_DIR': 'Destino',
            'PED_DESTINO_COL': 'Colonia',
            'PED_DESTINO_CIUDAD': 'Ciudad',
            'PED_ESTADO': 'Estado',
            'PED_BULTOS': 'Bultos',
            'PED_PESO_KG': 'Peso (kg)',
            'PED_COSTO_TOTAL': 'Costo Total',
            'PED_FORMA_PAGO': 'Forma Pago',
            'PED_FECHA_PEDIDO': 'Fecha Pedido',
            'PED_PRIORIDAD': 'Prioridad',
        }
    },
    'clientes': {
        'title': 'Reporte de Clientes',
        'columns': {
            'CLI_ID': 'ID',
            'CLI_RAZON_SOCIAL': 'Razon Social',
            'CLI_RFC': 'RFC',
            'CLI_CONTACTO': 'Contacto',
            'CLI_EMAIL': 'Email',
            'CLI_TELEFONO': 'Telefono',
            'CLI_TIPO_CLIENTE': 'Tipo',
            'CLI_ESTATUS': 'Estatus',
            'CLI_CIUDAD': 'Ciudad',
            'CLI_ESTADO': 'Estado',
        }
    },
    'choferes': {
        'title': 'Reporte de Choferes',
        'columns': {
            'CHO_ID': 'ID',
            'CHO_NOMBRE': 'Nombre',
            'CHO_APELLIDO': 'Apellido',
            'CHO_TELEFONO': 'Telefono',
            'CHO_EMAIL': 'Email',
            'CHO_LICENCIA': 'Licencia',
            'CHO_TIPO': 'Tipo',
            'CHO_ESTATUS': 'Estatus',
            'CHO_RFC': 'RFC',
        }
    },
    'vehiculos': {
        'title': 'Reporte de Vehiculos',
        'columns': {
            'VEH_ID': 'ID',
            'VEH_UNIDAD': 'Unidad',
            'VEH_PLACAS': 'Placas',
            'VEH_TIPO': 'Tipo',
            'VEH_MARCA': 'Marca',
            'VEH_MODELO': 'Modelo',
            'VEH_ANIO': 'Anio',
            'VEH_CAPACIDAD_KG': 'Capacidad KG',
            'VEH_ESTATUS': 'Estatus',
        }
    },
    'usuarios': {
        'title': 'Reporte de Usuarios',
        'columns': {
            'USU_ID': 'ID',
            'USU_NOMBRE': 'Nombre',
            'USU_USUARIO': 'Usuario',
            'USU_EMAIL': 'Email',
            'USU_ROL': 'Rol',
            'USU_ACTIVO': 'Activo',
        }
    },
    'pagos': {
        'title': 'Reporte de Pagos',
        'columns': {
            'TRP_ID': 'ID',
            'PED_ID': 'Pedido',
            'TRP_MONTO': 'Monto',
            'TRP_METODO': 'Metodo',
            'TRP_NUM_REFERENCIA': 'Referencia',
            'TRP_ESTATUS': 'Estatus',
            'TRP_FECHA_REGISTRO': 'Fecha',
        }
    },
    'rutas': {
        'title': 'Reporte de Rutas',
        'columns': {
            'PED_ID': 'ID',
            'PED_NUMERO': 'Folio',
            'CHOFER_ASIGNADO': 'Chofer',
            'UNIDAD_ASIGNADA': 'Unidad',
            'PED_DESTINO_COL': 'Colonia',
            'PED_DESTINO_CIUDAD': 'Ciudad',
            'PED_ESTADO': 'Estado',
            'PED_COSTO_TOTAL': 'Costo Total',
            'PED_FECHA_PEDIDO': 'Fecha Pedido',
            'PED_FECHA_ENTREGA_REAL': 'Fecha Entrega',
        }
    },
    'facturas': {
        'title': 'Reporte de Facturas',
        'columns': {
            'FAC_ID': 'ID',
            'FAC_FOLIO': 'Folio',
            'FAC_UUID': 'UUID',
            'FAC_RECEPTOR_RAZON': 'Cliente',
            'FAC_RECEPTOR_RFC': 'RFC',
            'FAC_TOTAL': 'Importe',
            'FAC_ESTATUS': 'Estado',
            'FAC_FECHA_EMISION': 'Fecha Emision',
        }
    }
}


# Singleton
export_service = ExportService()
