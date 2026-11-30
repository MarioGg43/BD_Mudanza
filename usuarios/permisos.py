"""Control de acceso de todo el sistema: se consulta PERMISOS_ROLES, nunca el nombre del rol."""
from functools import wraps

from django.http import JsonResponse
from django.shortcuts import render, redirect

from .models import PermisoRol, Usuario

# Catálogo fijo: desde la pantalla de roles los permisos se asignan, no se crean,
# porque un permiso que el código no controla no tendría ningún efecto.
CATALOGO = [
    ('Usuarios', 'USR_CONSULTAR', 'Ver el panel de usuarios'),
    ('Usuarios', 'USR_CREAR', 'Dar de alta usuarios'),
    ('Usuarios', 'USR_EDITAR_CORREO', 'Modificar el correo de un usuario'),
    ('Usuarios', 'USR_CAMBIAR_ROL', 'Cambiar el rol de un usuario'),
    ('Usuarios', 'USR_BAJA', 'Dar de baja y reactivar usuarios'),
    ('Usuarios', 'USR_RESET_CLAVE', 'Restablecer la clave de un usuario'),
    ('Roles', 'ROL_GESTIONAR', 'Ver, crear y editar roles y sus permisos'),
    ('Vehículos', 'VEH_GESTIONAR', 'Alta, modificación y baja de vehículos'),
    ('Personal', 'MUDANZAS_OPERAR', 'Ver el portal del personal y sus vehículos asignados'),
    ('Pedidos', 'PED_REGISTRAR', 'Registrar pedidos de mudanza'),
    ('Pedidos', 'PED_CONSULTAR', 'Consultar pedidos'),
    ('Pedidos', 'PED_GESTIONAR', 'Confirmar y finalizar pedidos (y ver los de todos)'),
    ('Pedidos', 'PED_ANULAR', 'Anular pedidos'),
    ('Pedidos', 'PED_COMPROBANTE', 'Emitir el comprobante del pedido'),
    ('Servicios', 'SRV_GESTIONAR', 'Alta, modificación y baja de servicios'),
    ('Objetos', 'OBJ_GESTIONAR', 'Alta, modificación y baja del catálogo de objetos'),
    ('Auditoría', 'AUD_CONSULTAR', 'Ver el log de auditoría (quién modificó o anuló qué)'),
    ('Reportes', 'REP_CONSULTAR', 'Ver los reportes del personal y de cambios y cancelaciones'),
    ('Reportes', 'REP_FINANZAS', 'Ver el reporte con montos (uso e ingresos de la flota)'),
    ('Alertas', 'CFG_GESTIONAR', 'Cambiar los umbrales de las alertas y notificaciones'),
    ('Materiales', 'MAT_GESTIONAR', 'Gestionar los materiales y su stock'),
]

# Permisos administrativos: quien no los tiene no puede crear, editar ni
# restablecer a un usuario cuyo rol sí los tiene (evita la escalada de privilegios).
PERMISOS_SENSIBLES = frozenset(
    [c for area, c, _ in CATALOGO
     if area in ('Usuarios', 'Roles', 'Vehículos', 'Servicios', 'Objetos', 'Auditoría', 'Reportes', 'Alertas', 'Materiales')]
    + ['PED_GESTIONAR', 'PED_ANULAR'])

PERMISOS_INICIALES = {
    'Administrador': [c for _, c, _ in CATALOGO if c != 'PED_REGISTRAR'],
    'Chofer': ['MUDANZAS_OPERAR'],
    'Ayudante de Carga': ['MUDANZAS_OPERAR'],
    'Cliente': ['PED_REGISTRAR', 'PED_CONSULTAR', 'PED_COMPROBANTE'],
}


def cartel_de_bloqueo(usuario):
    """Por qué esta persona no puede entrar (dada de baja o suspendida), para el cartel del login; None si puede."""
    if not usuario.Activo:
        return {'tipo': 'baja', 'titulo': 'Tu cuenta está dada de baja',
                'texto': 'No podés entrar al sistema. Si creés que es un error, hablá con el administrador.'}
    if usuario.suspendido:
        return {'tipo': 'suspension', 'titulo': 'Tu cuenta está suspendida',
                'texto': f'No podés entrar al sistema {usuario.suspension_texto}. '
                         'Si tenés dudas, hablá con el administrador.',
                'motivo': usuario.MotivoSuspension or ''}
    return None


def get_usuario_actual(request):
    dni = request.session.get('usuario_dni')
    if not dni:
        return None
    usuario = Usuario.objects.select_related('idRol').filter(DNI=dni).first()
    if usuario is None:
        return None
    cartel = cartel_de_bloqueo(usuario)
    if cartel:
        # lo dieron de baja o lo suspendieron con la sesión abierta: se cierra y el login le muestra por qué
        request.session.flush()
        request.session['cartel_login'] = cartel
        return None
    return usuario


def permisos_de(usuario):
    """Códigos de permiso del rol del usuario (se calculan una vez por objeto)."""
    if usuario is None:
        return set()
    if not hasattr(usuario, '_permisos'):
        usuario._permisos = set(PermisoRol.objects.filter(idRol_id=usuario.idRol_id)
                                .values_list('idPermiso__nom_permiso', flat=True))
    return usuario._permisos


def tiene_permiso(usuario, codigo):
    return codigo in permisos_de(usuario)


def puede_actuar_sobre_rol(actor, rol):
    """Quien gestiona roles puede todo; el resto, solo sobre roles cuyos permisos
    administrativos ya tiene."""
    propios = permisos_de(actor)
    if 'ROL_GESTIONAR' in propios:
        return True
    del_rol = set(PermisoRol.objects.filter(idRol=rol).values_list('idPermiso__nom_permiso', flat=True))
    return (del_rol & PERMISOS_SENSIBLES) <= propios


def requiere_permiso(codigo):
    """Para pantallas: sin sesión manda al login; sin el permiso responde 403."""
    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            usuario = get_usuario_actual(request)
            if not usuario:
                return redirect('login')
            if not tiene_permiso(usuario, codigo):
                return render(request, 'sin_permiso_accion.html', status=403)
            request.usuario = usuario
            return vista(request, *args, **kwargs)
        return envoltura
    return decorador


def requiere_permiso_api(codigo):
    """Para las operaciones JSON del panel: 401 sin sesión, 403 sin el permiso."""
    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            usuario = get_usuario_actual(request)
            if not usuario:
                return JsonResponse({'ok': False, 'error': 'Tenés que iniciar sesión.'}, status=401)
            if not tiene_permiso(usuario, codigo):
                return JsonResponse({'ok': False, 'error': 'No tenés permiso para esta operación.'}, status=403)
            request.usuario = usuario
            return vista(request, *args, **kwargs)
        return envoltura
    return decorador


def pantalla_inicio(usuario):
    """La primera pantalla que le corresponde según sus permisos."""
    p = permisos_de(usuario)
    # quien gestiona pedidos empieza por ahí: es lo que se usa todos los días
    if 'PED_GESTIONAR' in p and 'PED_CONSULTAR' in p:
        return redirect('tablero')  # el tablero, con lo de hoy y los avisos
    if 'USR_CONSULTAR' in p:
        return redirect('admin_dashboard')
    if 'PED_CONSULTAR' in p:
        return redirect('pedidos_lista')
    if 'PED_REGISTRAR' in p:
        return redirect('pedidos_nuevo')
    if 'MUDANZAS_OPERAR' in p:
        return redirect('usuario_portal')
    if 'VEH_GESTIONAR' in p:
        return redirect('lista_vehiculos')
    if 'SRV_GESTIONAR' in p:
        return redirect('servicios_lista')
    if 'ROL_GESTIONAR' in p:
        return redirect('roles_lista')
    return redirect('sin_permisos')
