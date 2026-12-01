"""Avisos al cliente por WhatsApp con un toque: el sistema arma el mensaje y abre WhatsApp con el texto
listo; el administrador lo envía. Mandarlos solos de verdad necesita la API de WhatsApp Business
(cuenta verificada, plantillas aprobadas y costo por mensaje): queda como mejora a futuro.

Qué se avisa:
- Confirmación: el pedido quedó confirmado (si la mudanza no es mañana: ahí va el recordatorio).
- Recordatorio: el día anterior a la mudanza.
- Reprogramación: cambió el horario (el último cambio que todavía no se avisó).
"""
from datetime import timedelta
from urllib.parse import quote

from django.utils import timezone

from usuarios.models import AvisoWhatsapp, Pedido
from . import reglas

DIAS = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']


def _cuando(momento):
    """«el jueves 03/12 a las 09:00»."""
    m = timezone.localtime(momento)
    return f'el {DIAS[m.weekday()]} {m:%d/%m} a las {m:%H:%M}'


def mensaje_confirmacion(p):
    cliente, chofer = p.idUsuario, p.chofer
    texto = (f'¡Hola {cliente.Nombre}! Te escribimos de Mudanzas y Fletes Salta. Tu mudanza (pedido N° {p.pk}) '
             f'quedó confirmada para {_cuando(p.inicio)}, desde {p.origen} hasta {p.destino}.')
    if chofer:
        texto += f' Va {chofer.Nombre} con el vehículo {p.patente_vehiculo_id}.'
    return texto + ' Cualquier consulta, respondé este mensaje.'


def mensaje_recordatorio(p):
    return (f'¡Hola {p.idUsuario.Nombre}! Te recordamos que mañana, {_cuando(p.inicio)[3:]}, pasamos por '
            f'{p.origen} para tu mudanza (pedido N° {p.pk}). Tené todo embalado y a mano. '
            'Si algo cambió, avisanos por acá.')


def mensaje(p, tipo, reprogramacion=None):
    if tipo == AvisoWhatsapp.REPROGRAMACION:
        return reglas.mensaje_reprogramacion(reprogramacion)
    if tipo == AvisoWhatsapp.RECORDATORIO:
        return mensaje_recordatorio(p)
    return mensaje_confirmacion(p)


def enlace(p, tipo, reprogramacion=None):
    """El enlace que abre WhatsApp con el mensaje listo, o '' si el cliente no tiene un teléfono que sirva."""
    telefono = reglas.telefono_whatsapp(p.idUsuario.Telefono)
    if not telefono:
        return ''
    return f'https://wa.me/{telefono}?text={quote(mensaje(p, tipo, reprogramacion))}'


def que_falta(p):
    """El aviso que le falta a este pedido, o None: (tipo, reprogramación)."""
    if p.estado not in Pedido.ACTIVOS or p.ya_empezo:
        return None
    avisos = list(p.avisos_whatsapp.all())
    ultima = next(iter(p.reprogramaciones.all()), None)  # la última primero
    if ultima and not any(a.idReprogramacion_id == ultima.pk for a in avisos):
        return AvisoWhatsapp.REPROGRAMACION, ultima
    if p.estado != Pedido.CONFIRMADO:
        return None
    manana = timezone.localdate() + timedelta(days=1)
    if p.fecha_servicio == manana:
        if not any(a.tipo == AvisoWhatsapp.RECORDATORIO for a in avisos):
            return AvisoWhatsapp.RECORDATORIO, None
    elif not avisos:
        return AvisoWhatsapp.CONFIRMACION, None
    return None


def pendientes():
    """Los avisos que faltan mandar, de las mudanzas que todavía no empezaron (la más próxima primero)."""
    hoy = timezone.localdate()
    pedidos = (Pedido.objects.filter(estado__in=Pedido.ACTIVOS, fecha_servicio__gte=hoy)
               .select_related('idUsuario', 'patente_vehiculo')
               .prefetch_related('avisos_whatsapp', 'reprogramaciones', 'personal__idUsuario')
               .order_by('fecha_servicio', 'hora_servicio'))
    lista = []
    for p in pedidos:
        falta = que_falta(p)
        if falta:
            tipo, reprogramacion = falta
            lista.append({'pedido': p, 'tipo': tipo, 'reprogramacion': reprogramacion,
                          'url': enlace(p, tipo, reprogramacion)})
    return lista


def para_el_detalle(p):
    """Lo que muestra el detalle del pedido: el aviso que falta (si hay), los que se pueden volver a
    mandar y los que ya se mandaron."""
    falta = que_falta(p)
    ultima = next(iter(p.reprogramaciones.all()), None)
    posibles = []
    if p.estado in Pedido.ACTIVOS and not p.ya_empezo:
        if p.estado == Pedido.CONFIRMADO:
            posibles.append((AvisoWhatsapp.CONFIRMACION, None))
            if p.fecha_servicio == timezone.localdate() + timedelta(days=1):
                posibles.append((AvisoWhatsapp.RECORDATORIO, None))
        if ultima:
            posibles.append((AvisoWhatsapp.REPROGRAMACION, ultima))
    opciones = [{'tipo': t, 'reprogramacion': r, 'url': enlace(p, t, r), 'falta': bool(falta and falta[0] == t)}
                for t, r in posibles]
    return {'opciones': opciones, 'falta': falta and falta[0],
            'enviados': list(p.avisos_whatsapp.select_related('usuario')),
            'tiene_telefono': bool(reglas.telefono_whatsapp(p.idUsuario.Telefono))}


def registrar(id_pedido, tipo, usuario, id_reprogramacion=None):
    """Anota que se le mandó el aviso al cliente."""
    if tipo not in dict(AvisoWhatsapp.TIPOS):
        raise reglas.ErrorPedido('Ese tipo de aviso no existe.')
    pedido = Pedido.objects.get(pk=id_pedido)
    reprogramacion = None
    if tipo == AvisoWhatsapp.REPROGRAMACION:
        reprogramacion = pedido.reprogramaciones.filter(pk=id_reprogramacion).first() if id_reprogramacion else None
        if reprogramacion is None:
            raise reglas.ErrorPedido('Falta el cambio de horario del que se avisó.')
    return AvisoWhatsapp.objects.create(idPedido=pedido, tipo=tipo, idReprogramacion=reprogramacion, usuario=usuario)
