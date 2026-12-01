from .permisos import get_usuario_actual, permisos_de


def seguridad(request):
    """Deja en todas las plantillas el usuario de la sesión, sus permisos y, a quien gestiona
    pedidos, las mudanzas que ya tendrían que haber terminado y nadie finalizó."""
    usuario = getattr(request, 'usuario', None) or get_usuario_actual(request)
    permisos = permisos_de(usuario)
    recordatorio, pendientes, en_curso = [], 0, 0
    if 'PED_GESTIONAR' in permisos:
        from pedidos.reglas import filtro_por_venir, recordatorio_finalizar
        from .models import Pedido
        recordatorio = recordatorio_finalizar()
        # el número al lado de «Pedidos» en el menú lateral: los que esperan que la empresa confirme
        pendientes = Pedido.objects.filter(filtro_por_venir(), estado=Pedido.PENDIENTE).count()
        en_curso = Pedido.objects.filter(estado=Pedido.CONFIRMADO, inicio_real__isnull=False, fin_real__isnull=True).count()
    # el número al lado de «Materiales»: los que quedaron por debajo del mínimo
    bajos = _materiales_bajos() if 'MAT_GESTIONAR' in permisos else 0
    # el personal (quien no pide mudanzas) usa el menú de secciones desplegables; el cliente, el de siempre
    menu = None
    if usuario and 'PED_REGISTRAR' not in permisos:
        from notificaciones.context_processors import contar
        from .menu import secciones
        vista = getattr(getattr(request, 'resolver_match', None), 'url_name', None)
        menu = secciones(permisos, request.path, vista, {'notificaciones': contar(request, usuario),
                                                         'pedidos': pendientes, 'materiales': bajos})
    return {'usuario_sesion': usuario, 'permisos': permisos, 'recordatorio_finalizar': recordatorio,
            'menu_personal': menu, 'pedidos_pendientes': pendientes, 'mudanzas_en_curso': en_curso,
            'ubicacion': ubicacion(request.path), 'materiales_bajos': bajos}


def _materiales_bajos():
    from pedidos.materiales import bajo_minimo
    return bajo_minimo().count()


# Dónde está la persona, para la barra debajo del menú: «Operación › Pedidos»
UBICACIONES = [
    ('/tablero/', 'Principal', 'Tablero'), ('/notificaciones/configuracion/', 'Seguridad', 'Umbrales de alertas'),
    ('/notificaciones/', 'Principal', 'Notificaciones'), ('/pedidos/', 'Operación', 'Pedidos'),
    ('/portal/mis-mudanzas/', 'Operación', 'Mis mudanzas realizadas'),
    ('/portal/', 'Operación', 'Portal del personal'), ('/vehiculos/', 'Catálogo', 'Vehículos'),
    ('/dias-sin-servicio/', 'Operación', 'Días sin servicio'),
    ('/servicios/', 'Catálogo', 'Servicios'), ('/objetos/', 'Catálogo', 'Objetos'),
    ('/materiales/', 'Catálogo', 'Materiales'),
    ('/reportes/', 'Análisis', 'Reportes'), ('/auditoria/', 'Análisis', 'Auditoría'),
    ('/panel/', 'Seguridad', 'Usuarios'), ('/usuarios/', 'Seguridad', 'Usuarios'), ('/roles/', 'Seguridad', 'Roles'), ('/mi-cuenta/', 'Cuenta', 'Mi cuenta'),
]


def ubicacion(ruta):
    for prefijo, seccion, titulo in UBICACIONES:
        if ruta.startswith(prefijo):
            return {'seccion': seccion, 'titulo': titulo}
    return {'seccion': 'Principal', 'titulo': 'Mudanzas y Fletes Salta'}
