"""
Agente 4: Chatbot de Soporte
Atiende clientes 24/7 con:
- Respuestas frecuentes (con lo que el sistema hace de verdad y la
  configuracion del tenant; nada de politicas inventadas)
- Estado de pedidos por numero (respetando el alcance del rol)
- Escalamiento a humano (abre un ticket real)

Toda la logica vive en ai_service.chat (unica implementacion del chat); esta
clase se mantiene como interfaz del agente.
"""
from typing import Dict, List


class SupportChatbot:
    def __init__(self):
        self.suggested_topics = ['rastrear', 'factura', 'pago', 'cancelar', 'reembolso', 'horario', 'agente']

    def get_response(self, message: str, context: Dict = None) -> Dict:
        from ai_service import chat
        ctx = dict(context or {})
        ctx['panel'] = 'support'
        result = chat(message, context=ctx, chat_history=[])
        confidence = {'escalation': 1.0, 'order_lookup': 0.95, 'info': 0.9, 'data': 0.9, 'ai': 0.7}.get(result.get('type'), 0.3)
        out = {k: v for k, v in result.items() if k != 'sql'}
        out['confidence'] = confidence
        return out

    def get_suggestions(self, partial_message: str) -> List[str]:
        partial_lower = (partial_message or '').lower()
        return [t for t in self.suggested_topics if partial_lower and t.startswith(partial_lower[:3])][:5]


support_chatbot = SupportChatbot()
