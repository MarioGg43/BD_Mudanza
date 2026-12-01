"""Reglas del ABM de usuarios (Hito 2). Las usan el panel de Django (views.py) y la API de React
(api/views_usuarios.py), así una regla se escribe una sola vez.
`actor` es quien hace la operación: no puede actuar sobre roles con más permisos que el suyo."""
from datetime import timedelta

from django.utils import timezone

from .models import Pedido, Rol, Usuario
from .permisos import puede_actuar_sobre_rol
from . import validaciones
from .reglas_roles import (error_baja_gestor, error_cambio_rol_gestor, error_cruce_cliente,
                           error_restablecer_clave)
from .utils import generate_temp_password, hash_password, nombre_usuario_libre, validate_strong_password

MENSAJE_ROL_SUPERIOR = 'No podés operar sobre un rol con más permisos administrativos que el tuyo.'


class ErrorUsuario(Exception):
    """Un error para mostrarle a la persona; `status` es el código HTTP (400 o 403)."""

    def __init__(self, mensaje, status=400, campo=None):
        self.status = status
        self.campo = campo  # el campo del formulario al que se refiere, si es uno solo
        super().__init__(mensaje)


def _puede(actor, rol):
    if not puede_actuar_sobre_rol(actor, rol):
        raise ErrorUsuario(MENSAJE_ROL_SUPERIOR, 403)


def crear_usuario(actor, dni, apellido, nombre, correo, clave, id_rol):
    """Alta con usuario automático (apellido + inicial) y cambio de clave obligatorio al entrar."""
    try:
        dni = validaciones.dni(dni)
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='dni')
    try:
        apellido = validaciones.persona(apellido, 'apellido')
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='apellido')
    try:
        nombre = validaciones.persona(nombre, 'nombre')
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='nombre')
    try:
        correo = validaciones.correo(correo)
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='correo')
    if Usuario.objects.filter(DNI=dni).exists():
        raise ErrorUsuario(f'El DNI {dni} ya se encuentra registrado.')
    if Usuario.objects.filter(Correo=correo).exists():
        raise ErrorUsuario(f'El correo {correo} ya se encuentra en uso.')
    valida, msg = validate_strong_password(clave)
    if not valida:
        raise ErrorUsuario(f'Clave no válida: {msg}')
    rol = Rol.objects.filter(id_rol=id_rol).first()
    if rol is None:
        raise ErrorUsuario('El rol indicado no existe.')
    _puede(actor, rol)
    return Usuario.objects.create(
        DNI=dni, Apellido=apellido, Nombre=nombre, Correo=correo,
        NombreUsuario=nombre_usuario_libre(apellido, nombre), Clave=hash_password(clave),
        Activo=True, DebeCambiarClave=True, idRol=rol)


def modificar_correo(actor, usuario, correo):
    """Por consigna del Hito 2, la modificación solo cambia el correo."""
    _puede(actor, usuario.idRol)
    try:
        correo = validaciones.correo(correo)
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='correo')
    if Usuario.objects.filter(Correo=correo).exclude(pk=usuario.pk).exists():
        raise ErrorUsuario('El correo ya pertenece a otro usuario.')
    usuario.Correo = correo
    usuario.save()
    return usuario


def dar_de_baja(actor, usuario):
    """Baja lógica: queda inactivo con la fecha de baja."""
    if usuario.pk == actor.pk:
        raise ErrorUsuario('No podes darte de baja a vos mismo.')
    _puede(actor, usuario.idRol)
    error = error_baja_gestor(usuario)
    if error:
        raise ErrorUsuario(error)
    from pedidos.reglas import tiene_pedidos_activos  # pedidos depende de usuarios
    if tiene_pedidos_activos(idUsuario=usuario):
        raise ErrorUsuario('El usuario tiene pedidos pendientes o confirmados. Anulalos antes de darlo de baja.')
    _sin_mudanzas_asignadas(usuario, 'darle de baja la cuenta')
    usuario.Activo = False
    usuario.FechaBaja = timezone.now()
    usuario.save()
    return usuario


def reactivar(actor, usuario):
    _puede(actor, usuario.idRol)
    usuario.Activo = True
    usuario.FechaBaja = None
    usuario.save()
    return usuario


MAX_DIAS_SUSPENSION = 365


def mudanzas_en_suspension(usuario, hasta=None):
    """Las mudanzas que tiene asignadas desde hoy hasta ese día (o todas, si no hay fecha) y que
    todavía no terminaron: con la suspensión no las podría hacer."""
    mudanzas = Pedido.objects.filter(estado__in=Pedido.ACTIVOS, personal__idUsuario=usuario,
                                     fecha_servicio__gte=timezone.localdate() - timedelta(days=1))
    if hasta:
        mudanzas = mudanzas.filter(fecha_servicio__lte=hasta)
    hoy = timezone.localdate()
    # la de ayer cuenta solo si todavía está en curso (una mudanza larga que empezó ayer)
    return [p for p in mudanzas.distinct().order_by('fecha_servicio', 'hora_servicio')
            if p.fecha_servicio >= hoy or p.en_curso]


def _sin_mudanzas_asignadas(usuario, para_que):
    """Si el empleado tiene mudanzas que todavía no terminaron, hay que pasárselas a otra persona antes."""
    tiene = mudanzas_en_suspension(usuario)
    if tiene:
        lista = ', '.join(f'N° {p.pk} ({p.fecha_servicio:%d/%m})' for p in tiene)
        raise ErrorUsuario(f'Tiene mudanzas asignadas: {lista}. Asigná a otra persona en esos pedidos y después '
                           f'podés {para_que}.')


def suspender(actor, usuario, hasta=None, motivo=''):
    """Suspende a un empleado: por unos días (hasta esa fecha inclusive, después vuelve solo) o, sin
    fecha, hasta que el administrador la levante. Mientras dura no puede entrar ni se le asignan mudanzas.
    No es la baja: no se toca el «Activo»."""
    if usuario.pk == actor.pk:
        raise ErrorUsuario('No podés suspenderte a vos mismo.')
    _puede(actor, usuario.idRol)
    if usuario.idRol.nom_rol == 'Cliente':
        raise ErrorUsuario('A un cliente no se lo suspende: si hace falta, se lo da de baja.')
    if not usuario.Activo:
        raise ErrorUsuario('Esa cuenta está dada de baja: no hace falta suspenderla.')
    error = error_baja_gestor(usuario)
    if error:
        raise ErrorUsuario(error)
    hoy = timezone.localdate()
    if hasta is not None:
        if hasta < hoy:
            raise ErrorUsuario('La fecha de fin no puede ser de un día que ya pasó.', campo='hasta')
        if (hasta - hoy).days > MAX_DIAS_SUSPENSION:
            raise ErrorUsuario('Una suspensión con fecha puede durar hasta un año. Si es por más tiempo, '
                               'elegí «hasta que la levante».', campo='hasta')
    try:
        motivo = validaciones.texto_con_sentido(motivo, 'el motivo', minimo_letras=5)
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='motivo')
    if len(motivo) > 150:
        raise ErrorUsuario('El motivo puede tener hasta 150 caracteres.', campo='motivo')
    tiene = mudanzas_en_suspension(usuario, hasta)
    if tiene:
        lista = ', '.join(f'N° {p.pk} ({p.fecha_servicio:%d/%m})' for p in tiene)
        raise ErrorUsuario(f'Tiene mudanzas asignadas en esos días: {lista}. Asigná a otra persona en esos '
                           'pedidos y después suspendé la cuenta.')
    usuario.SuspendidoDesde = timezone.now()
    usuario.SuspendidoHasta = hasta
    usuario.MotivoSuspension = motivo
    usuario.save()
    return usuario


def levantar_suspension(actor, usuario):
    _puede(actor, usuario.idRol)
    if usuario.SuspendidoDesde is None:
        raise ErrorUsuario('Esa cuenta no está suspendida.')
    usuario.SuspendidoDesde = usuario.SuspendidoHasta = usuario.MotivoSuspension = None
    usuario.save()
    return usuario


def restablecer_clave(actor, usuario, nueva=''):
    """Pone una clave provisoria (la elegida o una al azar) y exige cambiarla al entrar."""
    _puede(actor, usuario.idRol)
    error = error_restablecer_clave(usuario)
    if error:
        raise ErrorUsuario(error)
    nueva = (nueva or '').strip()
    if nueva:
        valida, msg = validate_strong_password(nueva)
        if not valida:
            raise ErrorUsuario(msg)
    clave = nueva or generate_temp_password(10)
    usuario.set_clave(clave)
    usuario.DebeCambiarClave = True
    usuario.save()
    return clave


def cambiar_clave_provisoria(usuario, actual, nueva, confirmar):
    """La persona reemplaza la clave provisoria que le dio la empresa por una suya. Valida
    la clave actual, que las dos nuevas coincidan, que sea fuerte y que no repita la provisoria."""
    if not usuario.Activo:
        raise ErrorUsuario('El usuario se encuentra dado de baja (Inactivo).', 403)
    if usuario.suspendido:
        raise ErrorUsuario(f'Tu cuenta está suspendida {usuario.suspension_texto}.', 403)
    if not usuario.verificar_clave(actual):
        raise ErrorUsuario('La clave actual no coincide.')
    if nueva != confirmar:
        raise ErrorUsuario('Las contraseñas no coinciden.')
    valida, msg = validate_strong_password(nueva)
    if not valida:
        raise ErrorUsuario(msg)
    if (nueva or '').strip() == (actual or '').strip():
        raise ErrorUsuario('La clave nueva tiene que ser distinta de la provisoria.')
    usuario.set_clave(nueva)
    usuario.DebeCambiarClave = False
    usuario.save()
    return usuario


MENSAJE_DATOS_NO_COINCIDEN = 'El DNI y el correo no coinciden con ninguna cuenta de cliente.'


def recuperar_clave_cliente(dni, correo, nueva, confirmar):
    """«Olvidé mi contraseña» para clientes: con el DNI y el correo de la cuenta (tienen que
    coincidir los dos) elige una clave nueva. No se muestra ni se genera ninguna clave. Al
    personal le restablece la clave el administrador. Si los datos no coinciden, el mensaje es
    el mismo exista o no la cuenta, para no revelar quién está registrado."""
    usuario = Usuario.objects.select_related('idRol').filter(
        DNI=dni, Correo=(correo or '').strip().lower()).first() if str(dni or '').isdigit() else None
    if usuario is None or usuario.idRol.nom_rol != 'Cliente':
        raise ErrorUsuario(MENSAJE_DATOS_NO_COINCIDEN)
    if not usuario.Activo:
        raise ErrorUsuario('El usuario se encuentra dado de baja (Inactivo).', 403)
    if nueva != confirmar:
        raise ErrorUsuario('Las contraseñas no coinciden.')
    valida, msg = validate_strong_password(nueva)
    if not valida:
        raise ErrorUsuario(msg)
    usuario.set_clave(nueva)
    usuario.DebeCambiarClave = False
    usuario.save()
    return usuario


def cambiar_rol(actor, usuario, id_rol):
    """Devuelve el rol anterior."""
    if usuario.pk == actor.pk:
        raise ErrorUsuario('No podes cambiar tu propio rol.')
    rol = Rol.objects.filter(id_rol=id_rol).first() if str(id_rol or '').isdigit() else None
    if rol is None:
        raise ErrorUsuario('El rol indicado no existe.')
    if not (puede_actuar_sobre_rol(actor, usuario.idRol) and puede_actuar_sobre_rol(actor, rol)):
        raise ErrorUsuario(MENSAJE_ROL_SUPERIOR, 403)
    anterior = usuario.idRol
    if anterior.pk == rol.pk:
        raise ErrorUsuario(f'{usuario.NombreUsuario} ya tiene el rol {rol.nom_rol}.')
    error = error_cruce_cliente(usuario, rol) or error_cambio_rol_gestor(usuario, rol)
    if error:
        raise ErrorUsuario(error)
    _sin_mudanzas_asignadas(usuario, 'cambiarle el rol')  # un chofer que pasa a ayudante dejaría el camión sin chofer
    usuario.idRol = rol
    usuario.save()
    return anterior


# ---- «Mi cuenta»: cada persona cambia lo suyo (no hace falta ningún permiso de administración) ----
def _validar_telefono(telefono):
    """Opcional. Si se escribe: con código de área (ver validaciones.telefono)."""
    try:
        return validaciones.telefono(telefono)
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='telefono')


def actualizar_mis_datos(usuario, correo, telefono):
    """El cliente cambia su correo y su teléfono desde «Mi cuenta». El correo sigue siendo único."""
    try:
        correo = validaciones.correo(correo)
    except validaciones.DatoInvalido as e:
        raise ErrorUsuario(str(e), campo='correo')
    if Usuario.objects.filter(Correo=correo).exclude(pk=usuario.pk).exists():
        raise ErrorUsuario('Ese correo ya lo usa otra cuenta.', campo='correo')
    usuario.Telefono = _validar_telefono(telefono)
    usuario.Correo = correo
    usuario.save()
    return usuario


def cambiar_mi_clave(usuario, actual, nueva, confirmar):
    """Cambio de clave voluntario desde «Mi cuenta»: pide la clave actual, como en cualquier sistema."""
    if not usuario.verificar_clave(actual or ''):
        raise ErrorUsuario('La clave actual no coincide.', campo='actual')
    if nueva != confirmar:
        raise ErrorUsuario('Las dos claves nuevas no coinciden.', campo='confirmar')
    valida, msg = validate_strong_password(nueva)
    if not valida:
        raise ErrorUsuario(msg, campo='nueva')
    if (nueva or '').strip() == (actual or '').strip():
        raise ErrorUsuario('La clave nueva tiene que ser distinta de la actual.', campo='nueva')
    usuario.set_clave(nueva)
    usuario.DebeCambiarClave = False
    usuario.save()
    return usuario
