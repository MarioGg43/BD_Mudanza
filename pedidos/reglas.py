"""Reglas del pedido de mudanza (Hito 3).

Las vistas solo arman los datos y muestran el resultado: todo lo que decide si un
pedido es válido, cuánto cuesta y a qué estado pasa vive acá. Cada operación que
escribe corre en una transacción: o se guarda todo, o no se guarda nada.
"""
import re
import unicodedata
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import provincias
from usuarios.models import (DetallePedido, DiaSinServicio, InventarioDetalle, Objeto, Pedido, PersonalPedido,
                             Reprogramacion, Servicio, Usuario, Vehiculo)

MAX_DIAS_ADELANTO = 365
MAX_CANTIDAD = 999
MAX_DIRECCION = 200
MAX_OBSERVACION = 200


def _con_palabras(texto):
    """Un motivo u observación con sentido: al menos 3 letras, no «aaaa» ni «.....», y sin malas palabras
    ni cosas escritas en broma («jajaja», «asdf»)."""
    from usuarios.validaciones import letras, repite_letras, sin_sentido
    return letras(texto) >= 3 and not repite_letras(texto, 4) and not sin_sentido(texto)


def _que_falla(texto, que, si_no):
    """El mensaje que corresponde: si es grosero o en broma, eso; si no, el de siempre (`si_no`)."""
    from usuarios.validaciones import mensaje_sin_sentido
    return mensaje_sin_sentido(texto, que) or si_no


def tiene_pedidos_activos(**filtro):
    """¿Hay pedidos Pendientes o Confirmados de hoy en adelante? (patente_vehiculo=... o idUsuario=...)"""
    return Pedido.objects.filter(estado__in=Pedido.ACTIVOS, fecha_servicio__gte=timezone.localdate(),
                                 **filtro).exists()


class ErrorPedido(Exception):
    """Errores de validación como {campo: mensaje}; '__all__' es un error general."""

    def __init__(self, errores):
        if isinstance(errores, str):
            errores = {'__all__': errores}
        self.errores = errores
        super().__init__(' '.join(errores.values()))


# Duración estimada de un servicio principal, en horas (de 5 horas a 5 días)
MIN_HORAS, MAX_HORAS = 5, 120


def inicio_de(fecha, hora):
    """Fecha y hora de inicio con zona horaria, igual que Pedido.inicio."""
    return timezone.make_aware(datetime.combine(fecha, hora))


def pedidos_que_se_cruzan(inicio, horas, excluir=None):
    """Pedidos activos cuyo horario se superpone con [inicio, inicio + horas).
    Uno que termina justo cuando empieza el otro no se cruza. Un pendiente vencido no
    ocupa nada: nadie lo confirmó y su hora ya pasó."""
    fin = inicio + timedelta(hours=horas)
    # Solo pueden cruzarse los que empiezan entre MAX_HORAS antes y el fin del nuevo
    desde = timezone.localtime(inicio - timedelta(hours=MAX_HORAS)).date()
    hasta = timezone.localtime(fin).date()
    cerca = Pedido.objects.filter(estado__in=Pedido.ACTIVOS, fecha_servicio__range=(desde, hasta)) \
                          .exclude(filtro_vencidos())
    if excluir is not None:
        cerca = cerca.exclude(pk=excluir.pk)
    return [p for p in cerca if p.inicio < fin and p.fin > inicio]


def vehiculos_libres(inicio, horas, pedido=None):
    """Vehículos en estado Disponible sin otra mudanza que se superponga en ese horario."""
    ocupados = {p.patente_vehiculo_id for p in pedidos_que_se_cruzan(inicio, horas, pedido)}
    return Vehiculo.objects.filter(estado='Disponible').exclude(patente__in=ocupados).order_by('patente')


def motivo_sin_vehiculos():
    """Por qué no hay vehículos libres en ese horario, para explicárselo al cliente."""
    disponibles = Vehiculo.objects.filter(estado='Disponible').count()
    if not disponibles:
        return 'No hay vehículos disponibles: están en mantenimiento, en viaje o fuera de servicio.'
    if disponibles == 1:
        return 'El único vehículo disponible ya tiene una mudanza en ese horario. Probá con otra fecha u hora.'
    return (f'Los {disponibles} vehículos disponibles ya tienen una mudanza en ese horario. '
            'Probá con otra fecha u hora.')


def _validar_fecha(fecha, errores):
    hoy = timezone.localdate()
    if not fecha:
        errores['fecha_servicio'] = 'Elegí la fecha de la mudanza.'
    elif fecha < hoy:
        errores['fecha_servicio'] = 'La fecha de la mudanza tiene que ser de hoy en adelante.'
    elif fecha > hoy + timedelta(days=MAX_DIAS_ADELANTO):
        errores['fecha_servicio'] = 'Se puede reservar con un año de anticipación como máximo.'
    elif (cierre := cierre_del(fecha)):
        errores['fecha_servicio'] = f'El {fecha:%d/%m} la empresa no trabaja ({cierre.motivo}). Elegí otro día.'


# ---------------------------------------------------------------- días sin servicio
MAX_DIAS_CIERRE = 60


def cierre_del(fecha):
    """El cierre que incluye ese día (la empresa no trabaja), o None."""
    return DiaSinServicio.objects.filter(desde__lte=fecha, hasta__gte=fecha).first()


def dias_cerrados(desde, hasta):
    """{fecha: motivo} de cada día sin servicio entre esas fechas (para el calendario)."""
    dias = {}
    for c in DiaSinServicio.objects.filter(hasta__gte=desde, desde__lte=hasta):
        dia = max(c.desde, desde)
        while dia <= min(c.hasta, hasta):
            dias[dia] = c.motivo
            dia += timedelta(days=1)
    return dias


def proximos_cierres(dias=MAX_DIAS_ADELANTO):
    """Los cierres de hoy en adelante (hasta un año, o los próximos `dias`)."""
    hoy = timezone.localdate()
    return list(DiaSinServicio.objects.filter(hasta__gte=hoy, desde__lte=hoy + timedelta(days=dias))
                .select_related('usuario'))


def cerrar_dias(usuario, desde, hasta, motivo):
    """La empresa no trabaja de `desde` a `hasta` (o solo `desde`). No se puede cerrar un día que ya
    tiene mudanzas pendientes o confirmadas: primero se reprograman o se anulan. Si algo no es válido
    lanza ErrorPedido."""
    errores = {}
    hoy = timezone.localdate()
    hasta = hasta or desde
    motivo = ' '.join((motivo or '').split())
    if not desde:
        errores['desde'] = 'Elegí desde qué día.'
    elif desde < hoy:
        errores['desde'] = 'No se puede cerrar un día que ya pasó.'
    elif hasta < desde:
        errores['hasta'] = '«Hasta» no puede ser antes que «Desde».'
    elif (hasta - desde).days + 1 > MAX_DIAS_CIERRE:
        errores['hasta'] = f'Se pueden cerrar hasta {MAX_DIAS_CIERRE} días seguidos.'
    elif hasta > hoy + timedelta(days=MAX_DIAS_ADELANTO):
        errores['hasta'] = 'Se puede cerrar con un año de anticipación como máximo.'
    if not _con_palabras(motivo):
        errores['motivo'] = _que_falla(motivo, 'el motivo', 'Escribí el motivo con palabras, por ejemplo: Día libre.')
    elif len(motivo) > 60:
        errores['motivo'] = 'El motivo puede tener hasta 60 caracteres.'
    if errores:
        raise ErrorPedido(errores)
    with transaction.atomic():
        ya = DiaSinServicio.objects.select_for_update().filter(hasta__gte=desde, desde__lte=hasta).first()
        if ya:
            raise ErrorPedido({'desde': f'Ya está cerrado {ya.periodo} ({ya.motivo}). Elegí otros días.'})
        mudanzas = list(Pedido.objects.filter(estado__in=Pedido.ACTIVOS, fecha_servicio__range=(desde, hasta))
                        .exclude(filtro_vencidos()).order_by('fecha_servicio', 'hora_servicio'))
        if mudanzas:
            lista = ', '.join(f'N° {p.pk} ({p.fecha_servicio:%d/%m} {p.hora_servicio:%H:%M})' for p in mudanzas)
            raise ErrorPedido({'desde': f'Esos días ya hay mudanzas: {lista}. Reprogramalas o anulalas y después '
                                        'cerrá los días.'})
        return DiaSinServicio.objects.create(desde=desde, hasta=hasta, motivo=motivo, usuario=usuario)


def abrir_dias(id_cierre):
    """Vuelve a abrir unos días cerrados. Un cierre que ya pasó queda como registro."""
    cierre = DiaSinServicio.objects.filter(pk=id_cierre).first()
    if cierre is None:
        raise ErrorPedido('Ese cierre ya no existe.')
    if cierre.hasta < timezone.localdate():
        raise ErrorPedido('Esos días ya pasaron: quedan como registro.')
    cierre.delete()
    return cierre


def _validar_hora(fecha, hora, errores):
    if not hora:
        errores['hora_servicio'] = 'Elegí la hora de inicio.'
    elif fecha == timezone.localdate() and hora <= timezone.localtime().time():
        errores['hora_servicio'] = 'Para hoy, elegí una hora que todavía no pasó.'


def _validar_direcciones(origen, destino, errores):
    for campo, valor, nombre in (('origen', origen, 'origen'), ('destino', destino, 'destino')):
        if not valor:
            errores[campo] = f'Escribí la dirección de {nombre}.'
        elif len(valor) > MAX_DIRECCION:
            errores[campo] = f'La dirección de {nombre} puede tener hasta {MAX_DIRECCION} caracteres.'
        # una localidad del listado oficial vale aunque parezca escrita al azar («Armstrong», «Riacho He-He»)
        elif len(valor.strip()) < 5 or not _con_palabras(provincias.para_revisar(valor)):
            errores[campo] = _que_falla(valor, f'la dirección de {nombre}', f'Escribí la dirección de {nombre} con la calle y el número.')
    if origen and destino and origen.lower() == destino.lower():
        errores['destino'] = 'El destino tiene que ser distinto del origen.'


# cuánto antes hay que pedir: para preparar el camión y el equipo; una mudanza nacional lleva más
ANTICIPACION_HORAS = 2
ANTICIPACION_NACIONAL_HORAS = 24


def anticipacion_horas(servicio):
    return ANTICIPACION_NACIONAL_HORAS if provincias.es_nacional(servicio) else ANTICIPACION_HORAS


def _validar_anticipacion(principal, fecha, hora, errores):
    """La mudanza tiene que ser al menos 2 horas después de ahora (24 si es nacional)."""
    if not principal or not fecha or not hora or 'fecha_servicio' in errores or 'hora_servicio' in errores:
        return
    horas = anticipacion_horas(principal)
    minimo = timezone.now() + timedelta(hours=horas)
    if inicio_de(fecha, hora) < minimo:
        # la primera hora de la lista (de 15 en 15 minutos) que ya cumple
        primera = timezone.localtime(minimo)
        resto = (-primera.minute) % 15
        primera = (primera + timedelta(minutes=resto)).replace(second=0, microsecond=0)
        errores['hora_servicio'] = (f'Con «{principal}» hay que pedir con {horas} horas de anticipación: '
                                    f'lo más pronto es el {primera:%d/%m} a las {primera:%H:%M}.')


def _validar_destino(principal, origen, destino, errores):
    """«Mudanza nacional» es entre provincias; los demás servicios, dentro de Salta."""
    if principal and origen and destino and 'origen' not in errores and 'destino' not in errores:
        mensaje = provincias.error_de_destino(principal, origen, destino)
        if mensaje:
            errores['servicio'] = mensaje


def _validar_servicios(id_servicio, ids_adicionales, errores):
    """Un servicio principal obligatorio y, opcionales, los adicionales (sin repetir)."""
    principal = None
    if id_servicio is None:
        errores['servicio'] = 'Elegí un servicio.'
    else:
        principal = Servicio.objects.filter(id_servicio=id_servicio, Activo=True,
                                            Categoria=Servicio.PRINCIPAL).first()
        if not principal:
            errores['servicio'] = 'Ese servicio ya no está disponible.'
    ids = list(dict.fromkeys(int(i) for i in ids_adicionales or ()))
    adicionales = list(Servicio.objects.filter(id_servicio__in=ids, Activo=True,
                                               Categoria=Servicio.ADICIONAL).order_by('Tipo_servicio'))
    if len(adicionales) != len(ids):
        errores['adicionales'] = 'Alguno de los adicionales elegidos ya no está disponible.'
    return principal, adicionales


def clave_objeto(texto):
    """Forma comparable de un nombre: sin mayúsculas, tildes ni signos, y en singular.
    «Sillas», «silla» y «SILLA» dan lo mismo; también «Colchón» y «colchones»."""
    t = unicodedata.normalize('NFKD', texto or '').encode('ascii', 'ignore').decode().lower()
    palabras = []
    for p in re.sub(r'[^a-z0-9 ]', ' ', t).split():
        if p.endswith('es') and len(p) > 4:
            p = p[:-2]
        elif p.endswith('s') and len(p) > 3:
            p = p[:-1]
        palabras.append(p)
    return ' '.join(palabras)


def _sin_sentido(texto):
    from usuarios.validaciones import sin_sentido
    return sin_sentido(texto)


SEP_OTRO = ' — '  # en la observación de «Otro»: el nombre de lo que es, y después el detalle


def _como_suena(clave):
    """La clave escrita como suena: sin h, b igual a v, s igual a z, c fuerte igual a k y sin letras
    dobles ni espacios. Así «eladera» suena como «heladera», «meza» como «mesa», «sila» como «silla» y
    «micro ondas» como «microondas»."""
    t = clave.replace(' ', '').replace('h', '').replace('v', 'b').replace('z', 's')
    t = re.sub(r'c([ei])', r's\1', t).replace('qu', 'k').replace('c', 'k')
    return re.sub(r'(.)\1+', r'\1', t)


def _distancia(a, b):
    """Cuántas letras hay que cambiar, agregar o sacar para pasar de una palabra a la otra."""
    fila = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        anterior, fila[0] = fila[0], i
        for j, y in enumerate(b, 1):
            anterior, fila[j] = fila[j], min(fila[j] + 1, fila[j - 1] + 1, anterior + (x != y))
    return fila[-1]


def parecido_del_catalogo(texto, objetos):
    """El objeto de la lista que la persona quiso escribir con un error de tipeo, o None. Las palabras
    cortas tienen que sonar igual; las de 5 letras o más admiten una letra distinta, y las de 9 o más, dos.
    Así «eladera», «heladeraa», «telebisor» o «lavaropas» se reconocen, pero «cama» no se confunde con «caja»."""
    escrito = _como_suena(clave_objeto(texto))
    if len(escrito) < 3:
        return None
    mejor = None
    numeros = re.sub(r'\D', '', texto or '')
    for o in objetos:
        if re.sub(r'\D', '', o.nom_objeto) != numeros:
            continue  # «Cama 3 plazas» no es un error de tipeo de «Cama 1 plaza»
        de_la_lista = _como_suena(clave_objeto(o.nom_objeto))
        tope = 0 if len(de_la_lista) < 5 else 1 if len(de_la_lista) < 9 else 2
        d = _distancia(escrito, de_la_lista)
        if d <= tope and (mejor is None or d < mejor[0]):
            mejor = (d, o)
    return mejor[1] if mejor else None


def _validar_items(items, errores):
    """Cada objeto sale del catálogo (OBJETOS): no se escriben nombres, así no hay variantes
    como «mesa» y «meza». Lo que no está en la lista va como «Otro», contado en la observación.
    Un mismo objeto va una sola vez por pedido: si son varios, se suma la cantidad."""
    if not items:
        errores['inventario'] = 'Agregá al menos un objeto.'
        return []
    activos = {o.pk: o for o in Objeto.objects.filter(Activo=True)}
    # para que «Otro» no se use con algo que ya está en la lista («silla» cuando existe «Sillas»)
    en_la_lista = {clave_objeto(o.nom_objeto): o for o in activos.values() if not o.es_otro}
    limpios, vistos = [], set()
    for n, item in enumerate(items, start=1):
        elegido = item.get('objeto')
        objeto = activos.get(getattr(elegido, 'pk', elegido))
        try:
            cantidad = int(item.get('cantidad'))
        except (TypeError, ValueError):
            errores['inventario'] = f'Objeto {n}: la cantidad tiene que ser un número.'
            continue
        observacion = (item.get('observacion') or '').strip()
        if elegido in (None, ''):
            errores['inventario'] = f'Objeto {n}: elegí qué es de la lista.'
        elif objeto is None:
            errores['inventario'] = f'Objeto {n}: ese objeto ya no está en la lista. Elegí otro.'
        elif objeto.es_otro and not observacion:
            errores['inventario'] = f'Objeto {n}: si elegís «Otro», contá en la observación qué es.'
        elif objeto.es_otro and clave_objeto(observacion.split(SEP_OTRO)[0]) in en_la_lista:
            nombre = observacion.split(SEP_OTRO)[0].strip()
            errores['inventario'] = (f'Objeto {n}: «{nombre}» ya está en la lista como '
                                     f'«{en_la_lista[clave_objeto(nombre)]}»: elegilo de ahí.')
        elif objeto.es_otro and parecido_del_catalogo(observacion.split(SEP_OTRO)[0], en_la_lista.values()):
            nombre = observacion.split(SEP_OTRO)[0].strip()
            parecido = parecido_del_catalogo(nombre, en_la_lista.values())
            errores['inventario'] = (f'Objeto {n}: «{nombre}» se parece a «{parecido}», que ya está en la lista. '
                                     f'Si es eso, elegilo de ahí; si es otra cosa, escribilo de otra forma.')
        elif not objeto.es_otro and objeto.pk in vistos:
            errores['inventario'] = f'Ya agregaste «{objeto}»: sumá la cantidad en una sola fila.'
        elif len(observacion) > MAX_OBSERVACION:
            errores['inventario'] = f'Objeto {n}: la observación puede tener hasta {MAX_OBSERVACION} caracteres.'
        elif observacion and _sin_sentido(observacion):
            errores['inventario'] = f'Objeto {n}: ' + _que_falla(observacion, 'lo que escribiste', '')
        elif not 1 <= cantidad <= MAX_CANTIDAD:
            errores['inventario'] = f'Objeto {n}: la cantidad va de 1 a {MAX_CANTIDAD}.'
        else:
            vistos.add(objeto.pk)
            limpios.append({'objeto': objeto, 'cantidad': cantidad,
                            'fragil': bool(item.get('fragil')), 'observacion': observacion or None})
    return limpios


def precio_principal(principal, vehiculo):
    """El servicio principal con el recargo por tamaño del camión (Chico 0 %, Mediano 25 %, Grande 50 %)."""
    return (principal.Precio_base * (100 + vehiculo.recargo) / 100).quantize(Decimal('0.01'))


def _puntos_validos(puntos):
    """Los puntos del mapa que se guardan: (lat, lon) dentro de la Argentina; lo demás se descarta
    (sin punto, el mapa busca la dirección por el texto, como antes)."""
    limpios = {}
    for lado in ('origen', 'destino'):
        punto = (puntos or {}).get(lado)
        try:
            lat, lon = (Decimal(str(round(float(x), 6))) for x in punto)
        except (TypeError, ValueError, InvalidOperation):
            lat = lon = None
        if lat is not None and not (-56 <= lat <= -21 and -74 <= lon <= -53):
            lat = lon = None
        limpios[f'lat_{lado}'], limpios[f'lon_{lado}'] = lat, lon
    return limpios


def registrar_pedido(cliente, fecha_servicio, hora_servicio, origen, destino, id_servicio, patente, items,
                     ids_adicionales=(), puntos=None, por_la_empresa=False):
    """Registra el pedido completo (cabecera, servicios e inventario) en una sola
    transacción y lo deja Pendiente. Total = principal según el camión + adicionales a su
    precio. Si algo no es válido lanza ErrorPedido. La anticipación mínima es para el cliente:
    con por_la_empresa (la mudanza de la demostración) no se controla."""
    errores = {}
    origen, destino = (origen or '').strip(), (destino or '').strip()
    _validar_fecha(fecha_servicio, errores)
    _validar_hora(fecha_servicio, hora_servicio, errores)
    _validar_direcciones(origen, destino, errores)
    principal, adicionales = _validar_servicios(id_servicio, ids_adicionales, errores)
    if not por_la_empresa:
        _validar_anticipacion(principal, fecha_servicio, hora_servicio, errores)
    _validar_destino(principal, origen, destino, errores)
    limpios = _validar_items(items, errores)
    if not patente:
        errores['vehiculo'] = 'Elegí un vehículo.'
    if errores:
        raise ErrorPedido(errores)

    with transaction.atomic():
        # Bloquea el vehículo: si dos clientes lo eligen para horarios que se cruzan, el segundo
        # espera a que el primero termine y después lo encuentra ocupado.
        # Este bloqueo depende de que la función abra su propia transacción y no haya leído nada
        # antes dentro de ella: quien la llame no debe envolverla en un atomic() externo que lea primero.
        horas = principal.Duracion_horas or MIN_HORAS
        vehiculo = Vehiculo.objects.select_for_update().filter(patente=patente).first()
        libres = vehiculos_libres(inicio_de(fecha_servicio, hora_servicio), horas)
        if not vehiculo or not libres.filter(patente=patente).exists():
            raise ErrorPedido({'vehiculo': 'Ese vehículo no está libre en ese horario. Elegí otro.'})

        precio = precio_principal(principal, vehiculo)
        total = precio + sum((s.Precio_base for s in adicionales), Decimal('0'))
        pedido = Pedido.objects.create(
            patente_vehiculo=vehiculo, idUsuario=cliente, Fecha_pedido=timezone.localdate(),
            fecha_servicio=fecha_servicio, hora_servicio=hora_servicio, duracion_horas=horas,
            origen=origen, destino=destino, estado=Pedido.PENDIENTE, total=total, **_puntos_validos(puntos))
        # Una fila por servicio, con el precio del día: si después cambia, el pedido no cambia
        DetallePedido.objects.bulk_create(
            [DetallePedido(idPedido=pedido, idServicio=principal, precio_unitario=precio, subtotal=precio)]
            + [DetallePedido(idPedido=pedido, idServicio=s, precio_unitario=s.Precio_base, subtotal=s.Precio_base)
               for s in adicionales])
        InventarioDetalle.objects.bulk_create([
            InventarioDetalle(idPedido=pedido, idObjeto=i['objeto'], Cantidad=i['cantidad'],
                              Fragil=i['fragil'], Observacion=i['observacion'])
            for i in limpios])
    return pedido


# acción: (estados desde los que se puede, estado al que pasa)
TRANSICIONES = {
    'confirmar': ((Pedido.PENDIENTE,), Pedido.CONFIRMADO),
    'finalizar': ((Pedido.CONFIRMADO,), Pedido.FINALIZADO),
    'anular': (Pedido.ACTIVOS, Pedido.ANULADO),
}


def _pasar_a(id_pedido, accion):
    """Bloquea el pedido y le cambia el estado en memoria; el que llama guarda."""
    desde, hacia = TRANSICIONES[accion]
    pedido = Pedido.objects.select_for_update().get(pk=id_pedido)
    if pedido.estado not in desde:
        raise ErrorPedido(f'No se puede {accion} un pedido en estado {pedido.estado}.')
    pedido.estado = hacia
    return pedido


# Avisos para el administrador. No son estados guardados: se calculan con la fecha y hora.
VENCIDO = 'Vencido'              # Pendiente cuya fecha y hora ya pasaron
PARA_FINALIZAR = 'Para finalizar'  # Confirmado cuya mudanza ya empezó y nadie finalizó
POR_CONFIRMAR = 'Por confirmar'    # Pendiente que se hace en los próximos días
SIN_CHOFER = 'Sin chofer'          # Confirmado que todavía no empezó y no tiene chofer asignado
DIAS_POR_CONFIRMAR = 2


def _ya_empezo():
    ahora = timezone.localtime()
    return Q(fecha_servicio__lt=ahora.date()) | Q(fecha_servicio=ahora.date(), hora_servicio__lte=ahora.time())


def filtro_por_venir():
    """Pendientes o confirmados que todavía no empezaron: la agenda de verdad."""
    return Q(estado__in=Pedido.ACTIVOS) & ~_ya_empezo()


def filtro_vencidos():
    """Pendientes cuya mudanza ya debía haber empezado."""
    return Q(estado=Pedido.PENDIENTE) & _ya_empezo()


def filtro_para_finalizar():
    """Confirmados cuya mudanza ya empezó: falta marcarlos como finalizados."""
    return Q(estado=Pedido.CONFIRMADO) & _ya_empezo()


def filtro_por_confirmar():
    """Pendientes de hoy a DIAS_POR_CONFIRMAR días, que todavía no vencieron."""
    limite = timezone.localdate() + timedelta(days=DIAS_POR_CONFIRMAR)
    return Q(estado=Pedido.PENDIENTE, fecha_servicio__lte=limite) & ~_ya_empezo()


def filtro_sin_chofer():
    """Confirmados por venir sin chofer (los de antes de que fuera obligatorio)."""
    return (Q(estado=Pedido.CONFIRMADO) & ~_ya_empezo()
            & ~Q(pk__in=PersonalPedido.objects.filter(Funcion=PersonalPedido.CHOFER).values('idPedido')))


def filtro_por_venir_sin_chofer():
    """Pendientes o confirmados que todavía no empezaron y no tienen chofer asignado."""
    return filtro_por_venir() & ~Q(pk__in=PersonalPedido.objects.filter(Funcion=PersonalPedido.CHOFER)
                                   .values('idPedido'))


ATRASADA = 'Atrasada'              # Confirmado que ya debía terminar y lo espera otra mudanza
HORAS_SIGUIENTE = 12               # cuánto después del fin se mira si hay otra mudanza esperando


def mudanzas_atrasadas():
    """{mudanza atrasada: la mudanza que la espera}. Está atrasada la confirmada que ya pasó su
    fin estimado, nadie finalizó, y cuyo vehículo o alguien de su personal tiene otra mudanza que
    empieza dentro de las HORAS_SIGUIENTE horas siguientes a ese fin. Si no la espera ninguna,
    alcanza con el aviso «Para finalizar»."""
    ahora = timezone.now()
    desde = timezone.localtime(ahora - timedelta(hours=MAX_HORAS + HORAS_SIGUIENTE)).date()
    confirmados = Pedido.objects.filter(estado=Pedido.CONFIRMADO, fecha_servicio__range=(desde, timezone.localdate()))
    pasadas = [p for p in confirmados.prefetch_related('personal') if p.fin_esperado <= ahora]
    atrasadas = {}
    for p in sorted(pasadas, key=lambda p: p.fin_esperado):
        limite = p.fin + timedelta(hours=HORAS_SIGUIENTE)
        personal = [x.idUsuario_id for x in p.personal.all()]
        candidatas = Pedido.objects.filter(
            Q(patente_vehiculo=p.patente_vehiculo_id) | Q(personal__idUsuario__in=personal),
            estado__in=Pedido.ACTIVOS,
            fecha_servicio__range=(timezone.localtime(p.fin).date(), timezone.localtime(limite).date()),
        ).exclude(pk=p.pk).exclude(filtro_vencidos()).distinct()
        siguientes = sorted((q for q in candidatas if p.fin <= q.inicio <= limite), key=lambda q: q.inicio)
        if siguientes:
            atrasadas[p] = siguientes[0]
    return atrasadas


def que_comparten(p, q):
    """Qué tienen en común dos mudanzas, para el aviso: «el vehículo AA123XR y Luciana Fernández»."""
    partes = [f'el vehículo {p.patente_vehiculo_id}'] if p.patente_vehiculo_id == q.patente_vehiculo_id else []
    comunes = Usuario.objects.filter(asignaciones__idPedido=p).filter(asignaciones__idPedido=q) \
                             .order_by('Apellido', 'Nombre').distinct()
    partes += [f'{u.Nombre} {u.Apellido}' for u in comunes]
    return ' y '.join([', '.join(partes[:-1]), partes[-1]]) if len(partes) > 1 else (partes[0] if partes else '')


def recordatorio_finalizar():
    """Confirmadas cuyo fin estimado ya pasó y nadie finalizó (las más viejas primero), con
    `atrasada` en las que además otra mudanza está esperando. Para el aviso de todas las pantallas
    del administrador (idea del proyecto de José)."""
    ahora = timezone.now()
    atrasadas = {p.pk for p in mudanzas_atrasadas()}
    confirmadas = Pedido.objects.filter(estado=Pedido.CONFIRMADO, fecha_servicio__lte=timezone.localdate()) \
                                .select_related('idUsuario', 'patente_vehiculo')
    vencidas = sorted((p for p in confirmadas if p.fin_esperado <= ahora), key=lambda p: p.fin_esperado)
    for p in vencidas:
        p.atrasada = p.pk in atrasadas
    return vencidas


def filtro_atrasadas():
    return Q(pk__in=[p.pk for p in mudanzas_atrasadas()])


AVISOS = {ATRASADA: filtro_atrasadas, VENCIDO: filtro_vencidos, PARA_FINALIZAR: filtro_para_finalizar,
          POR_CONFIRMAR: filtro_por_confirmar, SIN_CHOFER: filtro_sin_chofer}


def contar_avisos():
    """Cuántos pedidos hay en cada aviso (para la lista del administrador)."""
    return {nombre: Pedido.objects.filter(filtro()).count() for nombre, filtro in AVISOS.items()}


def _avisar(regla, *args):
    """Dispara una regla de notificación (Parcial N° 2, M3). Si el aviso falla, la operación del
    pedido sigue igual: se registra el error y listo."""
    from notificaciones import reglas as alertas  # notificaciones depende de pedidos, no al revés
    try:
        with transaction.atomic():
            getattr(alertas, regla)(*args)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception('No se pudo generar la notificación %s', regla)


def confirmar(id_pedido):
    """Un pedido vencido no se confirma: la fecha ya pasó, se anula."""
    with transaction.atomic():
        pedido = _pasar_a(id_pedido, 'confirmar')
        if pedido.ya_empezo:
            raise ErrorPedido('La fecha y hora de la mudanza ya pasaron sin confirmar: el pedido está vencido. '
                              'Anulalo y, si el cliente quiere, que pida una fecha nueva.')
        if not pedido.personal.filter(Funcion=PersonalPedido.CHOFER).exists():
            raise ErrorPedido('Asigná el chofer antes de confirmar el pedido.')
        pedido.save(update_fields=['estado'])
        _avisar('al_confirmar', pedido)  # regla 4: aviso y correo al cliente
    return pedido


def finalizar(id_pedido):
    """Solo se finaliza una mudanza que ya empezó (desde su fecha y hora de inicio)."""
    with transaction.atomic():
        pedido = _pasar_a(id_pedido, 'finalizar')
        if not pedido.ya_empezo:
            inicio = timezone.localtime(pedido.inicio)
            raise ErrorPedido(f'La mudanza todavía no empezó: se puede finalizar desde el '
                              f'{inicio:%d/%m/%Y} a las {inicio:%H:%M}.')
        pedido.save(update_fields=['estado'])
        from . import materiales
        materiales.registrar_cierre(pedido, None)  # si salieron materiales: todo gastado y todo devuelto
    return pedido


# ---------------------------------------------------------------- el chofer marca la mudanza
HORAS_ANTES_DE_EMPEZAR = 2  # «Empezamos» se puede tocar desde 2 horas antes del horario...


def se_puede_empezar(pedido, ahora=None):
    """...y hasta el final de ese día: una demora del mismo día se contempla, pero no se marcan
    mudanzas de días anteriores (que las finalice el administrador)."""
    ahora = ahora or timezone.now()
    return (pedido.inicio - timedelta(hours=HORAS_ANTES_DE_EMPEZAR) <= ahora
            and timezone.localtime(ahora).date() <= pedido.fecha_servicio)


def _del_chofer(id_pedido, usuario):
    """El pedido bloqueado, si `usuario` es su chofer (los ayudantes no marcan)."""
    pedido = Pedido.objects.select_for_update().get(pk=id_pedido)
    if not pedido.personal.filter(Funcion=PersonalPedido.CHOFER, idUsuario=usuario).exists():
        raise ErrorPedido('Solo el chofer de esta mudanza puede marcar que empezó o terminó.')
    if pedido.estado != Pedido.CONFIRMADO:
        raise ErrorPedido(f'El pedido N° {pedido.pk} está {pedido.estado.lower()}: no se puede marcar.')
    return pedido


def marcar_inicio(id_pedido, usuario):
    """«Empezamos»: el chofer guarda la hora real de inicio."""
    with transaction.atomic():
        pedido = _del_chofer(id_pedido, usuario)
        if pedido.inicio_real:
            raise ErrorPedido(f'Ya marcaste que empezó a las {timezone.localtime(pedido.inicio_real):%H:%M}.')
        desde = pedido.inicio - timedelta(hours=HORAS_ANTES_DE_EMPEZAR)
        if timezone.now() < desde:
            desde = timezone.localtime(desde)
            raise ErrorPedido(f'Todavía es temprano: se puede marcar desde el {desde:%d/%m} a las {desde:%H:%M}.')
        if not se_puede_empezar(pedido):
            raise ErrorPedido(f'Esta mudanza era el {pedido.fecha_servicio:%d/%m}: ya no se puede marcar. '
                              'Si la hicieron, avisale al administrador para que la finalice.')
        pedido.inicio_real = timezone.now()
        pedido.save(update_fields=['inicio_real'])
        from . import materiales
        # salen los materiales sugeridos por los servicios (si no alcanza, lo que hay)
        pedido.faltantes = [(m, sugerido, llevado) for m, sugerido, llevado in materiales.registrar_salida(pedido, usuario)
                            if llevado < sugerido]
    return pedido


def marcar_fin(id_pedido, usuario, usados=None):
    """«Terminamos»: el chofer guarda la hora real de fin y el pedido queda Finalizado
    (el chofer actúa como encargado de la mudanza). `usados` es lo que informa de los materiales:
    {id_material: cantidad gastada (consumibles) o devuelta (reutilizables)}; sin datos, todo
    gastado y todo devuelto."""
    from . import materiales
    with transaction.atomic():
        pedido = _del_chofer(id_pedido, usuario)
        if not pedido.inicio_real:
            raise ErrorPedido('Primero marcá «Empezamos».')
        try:
            materiales.registrar_cierre(pedido, usuario, usados)
        except materiales.ErrorMaterial as e:
            raise ErrorPedido(str(e))
        pedido.fin_real = timezone.now()
        pedido.estado = Pedido.FINALIZADO
        pedido.save(update_fields=['fin_real', 'estado'])
    return pedido


def anular(id_pedido, usuario, motivo):
    """Anula sin borrar: guarda fecha, motivo y usuario. Como un pedido anulado ya no
    cuenta como activo, el vehículo vuelve a estar libre en ese horario."""
    motivo = ' '.join((motivo or '').split())
    if not 5 <= len(motivo) <= 200:
        raise ErrorPedido({'motivo': 'El motivo tiene que tener entre 5 y 200 caracteres.'})
    if not _con_palabras(motivo):
        raise ErrorPedido({'motivo': _que_falla(motivo, 'el motivo', 'Escribí el motivo con palabras (al menos 3 letras).')})
    with transaction.atomic():
        pedido = _pasar_a(id_pedido, 'anular')
        pedido.fecha_anulacion = timezone.now()
        pedido.motivo_anulacion = motivo
        pedido.usuario_anulacion = usuario
        pedido.save(update_fields=['estado', 'fecha_anulacion', 'motivo_anulacion', 'usuario_anulacion'])
        from . import materiales
        materiales.devolver_todo(pedido, usuario)  # si la mudanza ya había salido, vuelve todo
        _avisar('al_anular', pedido)  # regla 3: cliente con muchas cancelaciones
    return pedido


def filtrar_pedidos(pedidos, desde=None, hasta=None, estado=None, id_servicio=None, id_cliente=None, patente=None):
    """Filtros de la consulta. Las fechas son de la mudanza (fecha_servicio)."""
    if desde:
        pedidos = pedidos.filter(fecha_servicio__gte=desde)
    if hasta:
        pedidos = pedidos.filter(fecha_servicio__lte=hasta)
    if estado in AVISOS:
        pedidos = pedidos.filter(AVISOS[estado]())
    elif estado:
        pedidos = pedidos.filter(estado=estado)
    if id_servicio:
        pedidos = pedidos.filter(detalles__idServicio_id=id_servicio)
    if id_cliente:
        pedidos = pedidos.filter(idUsuario_id=id_cliente)
    if patente:
        pedidos = pedidos.filter(patente_vehiculo_id=patente)
    return (pedidos.distinct()
            .select_related('idUsuario', 'patente_vehiculo')
            .prefetch_related('detalles__idServicio')
            .order_by('-id_pedido'))


# ---------------------------------------------------------------- asignar personal
ROL_CHOFER, ROL_AYUDANTE = 'Chofer', 'Ayudante de Carga'
MAX_AYUDANTES = 4  # con el chofer, el equipo es de hasta 5 personas


TAREAS = [t for t, _ in PersonalPedido.TAREAS]
HORAS_TAREA_MAX = 3


def horas_de_tarea(horas):
    """Cuánto dura solo la carga (o solo la descarga): la mitad de la mudanza, entre 1 y 3 horas."""
    return max(1, min(HORAS_TAREA_MAX, horas // 2))


def ventana(inicio, horas, tarea):
    """Desde y hasta cuándo está ocupada una persona en una mudanza, según su tarea: la mudanza
    completa, solo la primera parte (la carga en el origen) o solo la última (la descarga en el destino)."""
    fin = inicio + timedelta(hours=horas)
    parte = timedelta(hours=horas_de_tarea(horas))
    if tarea == PersonalPedido.CARGA:
        return inicio, inicio + parte
    if tarea == PersonalPedido.DESCARGA:
        return fin - parte, fin
    return inicio, fin


def ocupados_en(inicio, horas, tarea=PersonalPedido.COMPLETA, excluir=None):
    """Los ids del personal que en otra mudanza está ocupado en la parte que le tocaría con esa tarea.
    Así, quien solo carga a la mañana puede ir a otra mudanza a la tarde."""
    desde, hasta = ventana(inicio, horas, tarea)
    cruzados = pedidos_que_se_cruzan(desde, (hasta - desde).total_seconds() / 3600, excluir)
    ids = set()
    for x in PersonalPedido.objects.filter(idPedido__in=[p.pk for p in cruzados]).select_related('idPedido'):
        a, b = ventana(x.idPedido.inicio, x.idPedido.duracion_horas, x.Tarea)
        if a < hasta and b > desde:
            ids.add(x.idUsuario_id)
    return ids


def suspendidos_el(dia):
    """Los ids del personal suspendido ese día: no se les asignan mudanzas."""
    return {u.pk for u in Usuario.objects.filter(SuspendidoDesde__isnull=False) if u.suspendido_el(dia)}


def personal_libre(pedido, rol, tarea=PersonalPedido.COMPLETA):
    """Empleados activos de ese rol, no suspendidos ese día, sin otra mudanza que se superponga con la
    parte del pedido que les toca (igual que los vehículos). Los del propio pedido cuentan como libres
    para poder editarlo."""
    fuera = ocupados_en(pedido.inicio, pedido.duracion_horas, tarea, excluir=pedido) | suspendidos_el(pedido.fecha_servicio)
    return (Usuario.objects.filter(Activo=True, idRol__nom_rol=rol)
            .exclude(pk__in=fuera).order_by('Apellido', 'Nombre'))


def ayudantes_libres(pedido):
    """Los ayudantes que pueden hacer al menos una de las tareas, cada uno con `tareas_libres`: las que
    puede hacer (por ejemplo, solo cargar a la mañana si a la tarde tiene otra mudanza)."""
    libres = {t: set(personal_libre(pedido, ROL_AYUDANTE, t).values_list('pk', flat=True)) for t in TAREAS}
    todos = set().union(*libres.values())
    ayudantes = list(Usuario.objects.filter(pk__in=todos).order_by('Apellido', 'Nombre'))
    for a in ayudantes:
        a.tareas_libres = [t for t in TAREAS if a.pk in libres[t]]
    return ayudantes


def en_conflicto(pedido, inicio, horas):
    """Del personal de este pedido, quiénes no estarían libres si la mudanza pasa a ese horario
    (según la tarea de cada uno) o estarían suspendidos ese día."""
    suspendidos = suspendidos_el(timezone.localtime(inicio).date())
    ocupados = {}
    malos = []
    for x in pedido.personal.select_related('idUsuario'):
        if x.Tarea not in ocupados:
            ocupados[x.Tarea] = ocupados_en(inicio, horas, x.Tarea, excluir=pedido)
        if x.idUsuario_id in ocupados[x.Tarea] or x.idUsuario_id in suspendidos:
            malos.append(x)
    return malos


def asignar_personal(id_pedido, id_chofer, ids_ayudantes=(), tareas=None):
    """Asigna el chofer (obligatorio) y los ayudantes (opcionales) de un pedido que todavía no
    empezó. Reemplaza la asignación anterior. Cada ayudante lleva su tarea ({id: tarea}; si no se
    dice, la mudanza completa); el chofer siempre hace la mudanza completa porque maneja el camión.
    Si algo no es válido lanza ErrorPedido."""
    ids = list(dict.fromkeys(int(i) for i in ids_ayudantes or ()))
    tareas = {int(k): v for k, v in (tareas or {}).items()}
    with transaction.atomic():
        pedido = Pedido.objects.select_for_update().get(pk=id_pedido)
        if pedido.estado not in Pedido.ACTIVOS:
            raise ErrorPedido(f'No se puede asignar personal a un pedido {pedido.estado.lower()}.')
        if pedido.ya_empezo:
            raise ErrorPedido('La mudanza ya empezó: el personal no se puede cambiar.')
        # bloquea a las personas elegidas: si dos pedidos del mismo día las piden a la vez, el segundo espera
        list(Usuario.objects.select_for_update().filter(pk__in=[i for i in [id_chofer, *ids] if i]))
        errores = {}
        chofer = personal_libre(pedido, ROL_CHOFER).filter(pk=id_chofer).first() \
            if id_chofer else None
        if not id_chofer:
            errores['chofer'] = 'Elegí el chofer.'
        elif chofer is None:
            errores['chofer'] = 'Ese chofer no está libre en ese horario. Elegí otro.'
        ayudantes = []
        if len(ids) > MAX_AYUDANTES:
            errores['ayudantes'] = (f'El equipo es de hasta {MAX_AYUDANTES + 1} personas: el chofer y '
                                    f'{MAX_AYUDANTES} ayudantes.')
        elif any(tareas.get(i, PersonalPedido.COMPLETA) not in TAREAS for i in ids):
            errores['ayudantes'] = 'Elegí la tarea de cada ayudante: mudanza completa, solo carga o solo descarga.'
        else:
            nombres = dict(PersonalPedido.TAREAS)
            libres = {a.pk: a for a in ayudantes_libres(pedido)}
            for i in ids:
                tarea = tareas.get(i, PersonalPedido.COMPLETA)
                a = libres.get(i)
                if a is None:
                    errores['ayudantes'] = 'Alguno de los ayudantes no está libre en ese horario.'
                elif tarea not in a.tareas_libres:
                    puede = ' o '.join(f'«{nombres[t]}»' for t in a.tareas_libres)
                    errores['ayudantes'] = (f'{a.Nombre} {a.Apellido} no está libre para «{nombres[tarea]}»: '
                                            f'tiene otra mudanza que se cruza. Puede hacer {puede}.')
                else:
                    ayudantes.append((a, tarea))
        if errores:
            raise ErrorPedido(errores)
        pedido.personal.all().delete()
        PersonalPedido.objects.bulk_create(
            [PersonalPedido(idPedido=pedido, idUsuario=chofer, Funcion=PersonalPedido.CHOFER)]
            + [PersonalPedido(idPedido=pedido, idUsuario=a, Funcion=PersonalPedido.AYUDANTE, Tarea=t)
               for a, t in ayudantes])
    return pedido


# ---------------------------------------------------------------- reprogramar
def reprogramar(id_pedido, usuario, fecha, hora, patente, motivo, observacion='', quitar_ocupados=False,
                id_chofer=None):
    """Cambia la fecha, la hora y, si hace falta, el vehículo de un pedido activo, y guarda el
    cambio en REPROGRAMACIONES (de cuándo a cuándo, por qué y quién). El vehículo tiene que estar
    libre en el horario nuevo. Si alguien del personal no lo está, se avisa quién; con
    quitar_ocupados se lo saca del pedido (si era el chofer, queda en el aviso «Sin chofer»).
    Con id_chofer se pone otro chofer, que tiene que estar libre en el horario nuevo (idea del
    proyecto de José). El precio no cambia aunque cambie el camión: es el acordado con el cliente.
    Si algo no es válido lanza ErrorPedido."""
    errores = {}
    observacion = (observacion or '').strip()
    _validar_fecha(fecha, errores)
    _validar_hora(fecha, hora, errores)
    if motivo not in dict(Reprogramacion.MOTIVOS):
        errores['motivo'] = 'Elegí el motivo de la lista.'
    elif motivo == 'Otro' and len(observacion) < 5:
        errores['observacion'] = 'Con «Otro», contá el motivo (5 caracteres o más).'
    elif observacion and not _con_palabras(observacion):
        errores['observacion'] = _que_falla(observacion, 'la observación', 'Escribí la observación con palabras (al menos 3 letras).')
    if len(observacion) > MAX_OBSERVACION:
        errores['observacion'] = f'La observación puede tener hasta {MAX_OBSERVACION} caracteres.'
    if errores:
        raise ErrorPedido(errores)

    with transaction.atomic():
        pedido = Pedido.objects.select_for_update().get(pk=id_pedido)
        if pedido.estado not in Pedido.ACTIVOS:
            raise ErrorPedido(f'No se puede reprogramar un pedido {pedido.estado.lower()}.')
        if (fecha, hora, patente) == (pedido.fecha_servicio, pedido.hora_servicio, pedido.patente_vehiculo_id):
            raise ErrorPedido('Es el mismo horario y el mismo vehículo que ya tiene: cambiá algo.')
        inicio = inicio_de(fecha, hora)
        vehiculo = Vehiculo.objects.select_for_update().filter(patente=patente).first()
        if not vehiculo or not vehiculos_libres(inicio, pedido.duracion_horas, pedido).filter(patente=patente).exists():
            raise ErrorPedido({'vehiculo': f'El vehículo {patente} no está libre en ese horario. '
                                           'Elegí otro vehículo u horario.'})

        # el personal asignado tiene que estar libre en el horario nuevo (cada uno en la parte que le toca)
        chofer_nuevo = None
        if id_chofer:
            fuera = ocupados_en(inicio, pedido.duracion_horas, excluir=pedido) | suspendidos_el(fecha)
            chofer_nuevo = (Usuario.objects.filter(pk=id_chofer, Activo=True, idRol__nom_rol=ROL_CHOFER)
                            .exclude(pk__in=fuera).first())
            if chofer_nuevo is None:
                raise ErrorPedido({'chofer': 'Ese chofer no está libre en el horario nuevo. Elegí otro.'})
        # si se pone otro chofer, el de antes se reemplaza: no importa si estaba ocupado
        ocupados = [x for x in en_conflicto(pedido, inicio, pedido.duracion_horas)
                    if not (chofer_nuevo and x.Funcion == PersonalPedido.CHOFER)]
        if ocupados and not quitar_ocupados:
            nombres = ', '.join(f'{x.idUsuario.Nombre} {x.idUsuario.Apellido}' for x in ocupados)
            raise ErrorPedido({'quitar_ocupados': f'No está libre en ese horario: {nombres}. Marcá «sacarlo del '
                                                  'pedido» y después asigná a otra persona, o elegí otro horario.'})
        PersonalPedido.objects.filter(pk__in=[x.pk for x in ocupados]).delete()
        if chofer_nuevo:
            pedido.personal.filter(Q(Funcion=PersonalPedido.CHOFER) | Q(idUsuario=chofer_nuevo)).delete()
            PersonalPedido.objects.create(idPedido=pedido, idUsuario=chofer_nuevo, Funcion=PersonalPedido.CHOFER)

        cambio = Reprogramacion.objects.create(
            idPedido=pedido, fecha_anterior=pedido.fecha_servicio, hora_anterior=pedido.hora_servicio,
            vehiculo_anterior_id=pedido.patente_vehiculo_id, fecha_nueva=fecha, hora_nueva=hora,
            vehiculo_nuevo=vehiculo, motivo=motivo, observacion=observacion or None, usuario=usuario)
        pedido.fecha_servicio, pedido.hora_servicio, pedido.patente_vehiculo = fecha, hora, vehiculo
        pedido.save(update_fields=['fecha_servicio', 'hora_servicio', 'patente_vehiculo'])
        _avisar('al_reprogramar', pedido, cambio)  # regla 4: aviso y correo al cliente
    return pedido


def telefono_whatsapp(telefono):
    """El teléfono como lo pide wa.me (código de país sin «+»): «387 411-2233» → «5493874112233».
    Vacío si no hay un número que sirva."""
    digitos = re.sub(r'\D', '', telefono or '')
    if digitos.startswith('54'):
        return digitos
    digitos = digitos.lstrip('0')
    return '549' + digitos if len(digitos) >= 8 else ''


def mensaje_reprogramacion(r):
    """Texto para avisarle al cliente por WhatsApp."""
    p, cliente = r.idPedido, r.idPedido.idUsuario
    antes = inicio_de(r.fecha_anterior, r.hora_anterior)
    ahora = inicio_de(r.fecha_nueva, r.hora_nueva)
    dias = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']
    cuando = lambda d: f'el {dias[d.weekday()]} {d:%d/%m} a las {d:%H:%M}'
    motivo = r.motivo_completo
    if r.motivo != 'Otro':
        motivo = motivo[0].lower() + motivo[1:]
    texto = (f'Hola {cliente.Nombre}, te escribimos de Mudanzas y Fletes Salta. Tu mudanza (pedido N° {p.pk}) '
             f'cambió de horario: era {cuando(timezone.localtime(antes))} y ahora es {cuando(timezone.localtime(ahora))}. '
             f'Motivo: {motivo}.')
    if r.vehiculo_nuevo_id != r.vehiculo_anterior_id:
        texto += f' Va el vehículo {r.vehiculo_nuevo_id}.'
    return texto + ' Disculpá las molestias.'


# ---------------------------------------------------------------- servicios, relevamiento y recargo
MAX_RECARGO = Decimal('10000000')


def recalcular_total(pedido):
    """Total = cada servicio a su precio guardado + el recargo del relevamiento."""
    pedido.total = sum((d.subtotal for d in pedido.detalles.all()), Decimal('0')) + (pedido.recargo or 0)
    pedido.save(update_fields=['total'])
    return pedido.total


def _poner_servicios(pedido, principal, adicionales):
    """Deja en el pedido ese principal y esos adicionales. Los que ya estaban conservan el precio
    con el que se pidieron; los nuevos van al precio de hoy (el principal, con el recargo del camión)."""
    actuales = {d.idServicio_id: d for d in pedido.detalles.all()}
    queda = {principal.pk} | {s.pk for s in adicionales}
    pedido.detalles.exclude(idServicio__in=queda).delete()
    for s in [principal, *adicionales]:
        if s.pk not in actuales:
            precio = precio_principal(s, pedido.patente_vehiculo) if s is principal else s.Precio_base
            DetallePedido.objects.create(idPedido=pedido, idServicio=s, precio_unitario=precio, subtotal=precio)


def editar_servicios(id_pedido, id_servicio, ids_adicionales=()):
    """El administrador cambia el servicio principal o los adicionales de un pedido activo. Si el
    principal dura distinto, el vehículo y el personal tienen que seguir libres con la duración nueva."""
    errores = {}
    principal, adicionales = _validar_servicios(id_servicio, ids_adicionales, errores)
    if errores:
        raise ErrorPedido(errores)
    with transaction.atomic():
        pedido = Pedido.objects.select_for_update().select_related('patente_vehiculo').get(pk=id_pedido)
        if pedido.estado not in Pedido.ACTIVOS:
            raise ErrorPedido(f'El pedido N° {pedido.pk} está {pedido.estado.lower()}: no se pueden cambiar los servicios.')
        mensaje = provincias.error_de_destino(principal, pedido.origen, pedido.destino)
        if mensaje:
            raise ErrorPedido({'servicio': mensaje})
        horas = principal.Duracion_horas or MIN_HORAS
        if horas != pedido.duracion_horas:
            if not vehiculos_libres(pedido.inicio, horas, pedido).filter(patente=pedido.patente_vehiculo_id).exists():
                raise ErrorPedido({'servicio': f'Con «{principal}» la mudanza dura {horas} h y el vehículo '
                                               f'{pedido.patente_vehiculo_id} no está libre todo ese tiempo.'})
            if en_conflicto(pedido, pedido.inicio, horas):
                raise ErrorPedido({'servicio': f'Con «{principal}» la mudanza dura {horas} h y alguien del personal '
                                               'no está libre todo ese tiempo. Cambiá el personal primero.'})
            pedido.duracion_horas = horas
            pedido.save(update_fields=['duracion_horas'])
        _poner_servicios(pedido, principal, adicionales)
        recalcular_total(pedido)
    return pedido


FALTA_FOTO = ('Encontraste cosas de más: sacá al menos una foto al llegar (una por cada cosa distinta, '
              'si podés). Es el respaldo ante el cliente.')


def relevamiento(id_pedido, usuario, reales, nuevos=(), ids_adicionales=(), exigir_fotos=True):
    """Lo que encuentra el chofer al llegar (después de «Empezamos»): la cantidad real de cada
    objeto (0 = no estaba), objetos que no se declararon y adicionales que hacen falta. Se guarda lo
    que había declarado el cliente para poder mostrar la diferencia. Si hay cosas de más, tiene que
    haber al menos una foto al llegar (es el respaldo). El chofer informa; el recargo, si corresponde,
    lo pone el administrador (poner_recargo). La app de React todavía no saca fotos: no se las pide."""
    errores = {}
    limpios = _validar_items(list(nuevos), errores) if nuevos else []
    if errores.get('inventario') == 'Agregá al menos un objeto.':
        errores.pop('inventario')
    if errores:
        raise ErrorPedido(errores)

    with transaction.atomic():
        pedido = _del_chofer(id_pedido, usuario)
        if not pedido.inicio_real:
            raise ErrorPedido('Primero marcá «Empezamos»: el relevamiento se hace al llegar.')
        items = {i.pk: i for i in pedido.inventario.select_related('idObjeto')}
        if exigir_fotos and not pedido.fotos.filter(momento='Llegada').exists() and _hay_de_mas(items, reales, limpios):
            raise ErrorPedido({'fotos': FALTA_FOTO})
        for id_item, cantidad in (reales or {}).items():
            item = items.get(int(id_item))
            if item is None:
                continue
            try:
                cantidad = int(cantidad)
            except (TypeError, ValueError):
                raise ErrorPedido({'inventario': f'La cantidad de «{item.idObjeto}» tiene que ser un número.'})
            if not 0 <= cantidad <= MAX_CANTIDAD:
                raise ErrorPedido({'inventario': f'La cantidad de «{item.idObjeto}» va de 0 a {MAX_CANTIDAD}.'})
            if cantidad != item.Cantidad:
                if item.cantidad_declarada is None:
                    item.cantidad_declarada = item.Cantidad
                item.Cantidad = cantidad
                item.save(update_fields=['Cantidad', 'cantidad_declarada'])
        ya_estan = {i.idObjeto_id for i in items.values() if not i.idObjeto.es_otro}
        for nuevo in limpios:
            if not nuevo['objeto'].es_otro and nuevo['objeto'].pk in ya_estan:
                raise ErrorPedido({'inventario': f'«{nuevo["objeto"]}» ya está en la lista: cambiá su cantidad real.'})
            InventarioDetalle.objects.create(idPedido=pedido, idObjeto=nuevo['objeto'], Cantidad=nuevo['cantidad'],
                                             Fragil=nuevo['fragil'], Observacion=nuevo['observacion'],
                                             cantidad_declarada=0)
        if not pedido.inventario.filter(Cantidad__gt=0).exists():
            raise ErrorPedido({'inventario': 'Tiene que quedar al menos un objeto para llevar.'})
        if ids_adicionales:
            errores = {}
            principal = next((d.idServicio for d in pedido.detalles.select_related('idServicio')
                              if d.idServicio.Categoria == Servicio.PRINCIPAL), None)
            actuales = [d.idServicio_id for d in pedido.detalles.all() if d.idServicio_id != getattr(principal, 'pk', None)]
            _, adicionales = _validar_servicios(principal.pk, [*actuales, *ids_adicionales], errores)
            if errores:
                raise ErrorPedido(errores)
            _poner_servicios(pedido, principal, adicionales)
        recalcular_total(pedido)
    return pedido


def _hay_de_mas(items, reales, nuevos):
    """Si el chofer encontró más de lo declarado: más cantidad de algo, o algo que no estaba."""
    if nuevos:
        return True
    for id_item, cantidad in (reales or {}).items():
        item = items.get(int(id_item))
        try:
            cantidad = int(cantidad)
        except (TypeError, ValueError):
            continue
        declarado = item.cantidad_declarada if item and item.cantidad_declarada is not None else getattr(item, 'Cantidad', 0)
        if item and cantidad > declarado:
            return True
    return False


ESTADOS_CON_RECARGO = (Pedido.CONFIRMADO, Pedido.FINALIZADO)


def _a_pesos(valor):
    """Un monto como lo escribe la gente: «20.000» o «$ 1.500» (los puntos son de miles y la coma, de
    los centavos). Vacío es 0. Un número que ya viene como número se usa tal cual."""
    if valor in (None, ''):
        return Decimal('0')
    if isinstance(valor, (int, float, Decimal)):
        return Decimal(str(valor))
    texto = str(valor).replace('$', '').replace(' ', '').replace('.', '').replace(',', '.')
    return Decimal(texto or '0')


def poner_recargo(id_pedido, usuario, monto, motivo=''):
    """El administrador decide el recargo con lo que encontró el chofer (las diferencias y las fotos).
    Con 0 se saca. Se puede desde que la mudanza empezó, y también después de finalizada."""
    motivo = ' '.join((motivo or '').split())
    try:
        monto = _a_pesos(monto)
    except (InvalidOperation, ValueError):
        monto = Decimal('-1')
    errores = {}
    if not Decimal('0') <= monto <= MAX_RECARGO:
        errores['monto'] = 'El recargo tiene que ser un monto de 0 en adelante.'
    elif monto > 0 and not 5 <= len(motivo) <= MAX_OBSERVACION:
        errores['motivo'] = 'Contá por qué se cobra el recargo (de 5 a 200 caracteres).'
    elif monto > 0 and not _con_palabras(motivo):
        errores['motivo'] = _que_falla(motivo, 'el motivo', 'Escribí el motivo del recargo con palabras (al menos 3 letras).')
    if errores:
        raise ErrorPedido(errores)
    with transaction.atomic():
        pedido = Pedido.objects.select_for_update().get(pk=id_pedido)
        if pedido.estado not in ESTADOS_CON_RECARGO or not (pedido.inicio_real or pedido.estado == Pedido.FINALIZADO):
            raise ErrorPedido('El recargo se pone cuando la mudanza ya empezó: con lo que encontró el chofer.')
        pedido.recargo, pedido.motivo_recargo = monto, (motivo if monto > 0 else None)
        pedido.save(update_fields=['recargo', 'motivo_recargo'])
        recalcular_total(pedido)
    return pedido


# ---------------------------------------------------------------- el cliente modifica o cancela
HORAS_LIMITE_CLIENTE = 24  # hasta 24 horas antes de la mudanza


def cliente_puede_cambiar(pedido, ahora=None):
    """El cliente puede modificar o cancelar su pedido activo hasta 24 h antes de la mudanza."""
    ahora = ahora or timezone.now()
    return pedido.estado in Pedido.ACTIVOS and ahora <= pedido.inicio - timedelta(hours=HORAS_LIMITE_CLIENTE)


def _del_cliente(id_pedido, cliente):
    pedido = Pedido.objects.select_for_update().get(pk=id_pedido)
    if pedido.idUsuario_id != cliente.pk:
        raise ErrorPedido('Ese pedido no es tuyo.')
    if pedido.estado not in Pedido.ACTIVOS:
        raise ErrorPedido(f'El pedido está {pedido.estado.lower()}: ya no se puede cambiar.')
    if not cliente_puede_cambiar(pedido):
        raise ErrorPedido(f'Faltan menos de {HORAS_LIMITE_CLIENTE} horas para la mudanza: para cambiarla o '
                          'cancelarla comunicate con la empresa.')
    return pedido


def cancelar_por_cliente(id_pedido, cliente, motivo):
    """El cliente cancela su mudanza (queda Anulada, con su motivo y su usuario)."""
    with transaction.atomic():
        _del_cliente(id_pedido, cliente)
    return anular(id_pedido, cliente, motivo)


def modificar_pedido(id_pedido, cliente, fecha_servicio, hora_servicio, origen, destino, id_servicio, patente,
                     items, ids_adicionales=(), puntos=None):
    """El cliente cambia su pedido hasta 24 h antes: fecha y hora, direcciones, servicios, objetos y
    vehículo, con las mismas reglas que al pedir y a los precios de hoy. Si estaba confirmado vuelve a
    Pendiente para que la empresa lo revise; el personal que no esté libre en el horario nuevo se saca."""
    errores = {}
    origen, destino = (origen or '').strip(), (destino or '').strip()
    _validar_fecha(fecha_servicio, errores)
    _validar_hora(fecha_servicio, hora_servicio, errores)
    if not errores and inicio_de(fecha_servicio, hora_servicio) < timezone.now() + timedelta(hours=HORAS_LIMITE_CLIENTE):
        errores['fecha_servicio'] = f'La fecha nueva tiene que ser con {HORAS_LIMITE_CLIENTE} horas de anticipación.'
    _validar_direcciones(origen, destino, errores)
    principal, adicionales = _validar_servicios(id_servicio, ids_adicionales, errores)
    _validar_destino(principal, origen, destino, errores)
    limpios = _validar_items(items, errores)
    if not patente:
        errores['vehiculo'] = 'Elegí un vehículo.'
    if errores:
        raise ErrorPedido(errores)

    with transaction.atomic():
        pedido = _del_cliente(id_pedido, cliente)
        horas = principal.Duracion_horas or MIN_HORAS
        inicio = inicio_de(fecha_servicio, hora_servicio)
        vehiculo = Vehiculo.objects.select_for_update().filter(patente=patente).first()
        if not vehiculo or not vehiculos_libres(inicio, horas, pedido).filter(patente=patente).exists():
            raise ErrorPedido({'vehiculo': 'Ese vehículo no está libre en ese horario. Elegí otro.'})
        if (fecha_servicio, hora_servicio) != (pedido.fecha_servicio, pedido.hora_servicio) \
                or patente != pedido.patente_vehiculo_id:
            Reprogramacion.objects.create(
                idPedido=pedido, fecha_anterior=pedido.fecha_servicio, hora_anterior=pedido.hora_servicio,
                vehiculo_anterior_id=pedido.patente_vehiculo_id, fecha_nueva=fecha_servicio, hora_nueva=hora_servicio,
                vehiculo_nuevo=vehiculo, motivo='Pedido del cliente', usuario=cliente, visto_cliente=True)
        PersonalPedido.objects.filter(pk__in=[x.pk for x in en_conflicto(pedido, inicio, horas)]).delete()
        pedido.fecha_servicio, pedido.hora_servicio, pedido.duracion_horas = fecha_servicio, hora_servicio, horas
        nuevos = _puntos_validos(puntos)
        for lado, texto_nuevo in (('origen', origen), ('destino', destino)):
            # si cambió la dirección pero llegó el mismo punto de antes, ese punto ya no corresponde
            viejo = (getattr(pedido, f'lat_{lado}'), getattr(pedido, f'lon_{lado}'))
            if texto_nuevo != getattr(pedido, lado) and viejo[0] is not None \
                    and (nuevos[f'lat_{lado}'], nuevos[f'lon_{lado}']) == viejo:
                nuevos[f'lat_{lado}'] = nuevos[f'lon_{lado}'] = None
        pedido.origen, pedido.destino, pedido.patente_vehiculo = origen, destino, vehiculo
        for campo, valor in nuevos.items():
            setattr(pedido, campo, valor)
        pedido.estado = Pedido.PENDIENTE
        pedido.save()
        # servicios e inventario como un pedido nuevo, a los precios de hoy
        pedido.detalles.all().delete()
        precio = precio_principal(principal, vehiculo)
        DetallePedido.objects.bulk_create(
            [DetallePedido(idPedido=pedido, idServicio=principal, precio_unitario=precio, subtotal=precio)]
            + [DetallePedido(idPedido=pedido, idServicio=s, precio_unitario=s.Precio_base, subtotal=s.Precio_base)
               for s in adicionales])
        pedido.inventario.all().delete()
        InventarioDetalle.objects.bulk_create([
            InventarioDetalle(idPedido=pedido, idObjeto=i['objeto'], Cantidad=i['cantidad'],
                              Fragil=i['fragil'], Observacion=i['observacion']) for i in limpios])
        recalcular_total(pedido)
    return pedido
