"""Fotos de la mudanza: el personal las saca con el celular al llegar (cómo estaba todo) y al entregar
(cómo quedó). Son el respaldo de la empresa y del cliente si hay un reclamo por daños.

- Las sube el chofer de la mudanza mientras está en curso (es el responsable), y el administrador.
- Las ven el administrador, el personal de esa mudanza y el cliente del pedido. No tienen una dirección
  pública: las entrega una vista que controla quién las pide (views_fotos.ver).
- En el celular se achican antes de subirlas (fotos.js); acá se vuelve a controlar el tipo y el tamaño.
"""
from usuarios.models import FotoPedido, Pedido, PersonalPedido
from .permisos import tiene_permiso
from .reglas import ErrorPedido

MAX_POR_MOMENTO = 12
MAX_BYTES = 6 * 1024 * 1024
# los primeros bytes de cada formato de imagen que se acepta
FIRMAS = {'jpg': (b'\xff\xd8\xff',), 'png': (b'\x89PNG\r\n\x1a\n',)}


def _formato(cabecera):
    """'jpg', 'png' o 'webp' según los primeros bytes; None si no es una imagen de esas."""
    for formato, firmas in FIRMAS.items():
        if any(cabecera.startswith(f) for f in firmas):
            return formato
    if cabecera[:4] == b'RIFF' and cabecera[8:12] == b'WEBP':
        return 'webp'
    return None


def _es_del_personal(usuario, pedido):
    return PersonalPedido.objects.filter(idPedido=pedido, idUsuario=usuario).exists()


def puede_ver(usuario, pedido):
    return bool(usuario) and (tiene_permiso(usuario, 'PED_GESTIONAR') or pedido.idUsuario_id == usuario.pk
                              or _es_del_personal(usuario, pedido))


def puede_subir(usuario, pedido):
    """El chofer de la mudanza, mientras está en curso; el administrador, también después."""
    if not usuario:
        return False
    if tiene_permiso(usuario, 'PED_GESTIONAR'):
        return pedido.en_curso or pedido.estado == Pedido.FINALIZADO
    return pedido.en_curso and PersonalPedido.objects.filter(
        idPedido=pedido, idUsuario=usuario, Funcion=PersonalPedido.CHOFER).exists()


def subir(pedido, usuario, momento, archivo):
    """Guarda una foto. Si algo no sirve lanza ErrorPedido con el motivo."""
    if not puede_subir(usuario, pedido):
        raise ErrorPedido('Las fotos las sube el chofer de la mudanza mientras está en curso.')
    if momento not in dict(FotoPedido.MOMENTOS):
        raise ErrorPedido('Elegí si la foto es de cuando llegaron o de cuando entregaron.')
    if archivo is None or not archivo.size:
        raise ErrorPedido('Elegí una foto.')
    if archivo.size > MAX_BYTES:
        raise ErrorPedido('La foto pesa demasiado (hasta 6 MB).')
    formato = _formato(archivo.read(12))
    archivo.seek(0)
    if formato is None:
        raise ErrorPedido('Ese archivo no es una foto: tiene que ser JPG, PNG o WEBP.')
    if pedido.fotos.filter(momento=momento).count() >= MAX_POR_MOMENTO:
        raise ErrorPedido(f'Ya hay {MAX_POR_MOMENTO} fotos de ese momento: alcanzan para el respaldo.')
    archivo.name = f'foto.{formato}'
    return FotoPedido.objects.create(idPedido=pedido, momento=momento, archivo=archivo, usuario=usuario)


AYUDAS = {FotoPedido.LLEGADA: 'Cómo estaba todo cuando llegaron: muebles, paredes y pisos.',
          FotoPedido.ENTREGA: 'Cómo quedó todo en el destino, antes de irse.'}


def momentos_de(pedido):
    """{clave: {clave, nombre, fotos, ayuda}} de los dos momentos, para mostrarlos."""
    todas = list(pedido.fotos.select_related('usuario'))
    return {clave: {'clave': clave, 'nombre': nombre, 'ayuda': AYUDAS[clave],
                    'fotos': [f for f in todas if f.momento == clave]}
            for clave, nombre in FotoPedido.MOMENTOS}


def borrar(foto, usuario):
    """La borra quien la sacó mientras la mudanza sigue en curso, o el administrador."""
    if not (tiene_permiso(usuario, 'PED_GESTIONAR')
            or (foto.usuario_id == usuario.pk and foto.idPedido.en_curso)):
        raise ErrorPedido('Esa foto la puede borrar quien la sacó, mientras la mudanza sigue en curso.')
    foto.delete()
