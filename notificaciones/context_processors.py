from usuarios.permisos import get_usuario_actual


def contar(request, usuario):
    """Las notificaciones sin leer de esa persona. Se cuentan una sola vez por pedido HTTP: las usan la
    campanita y el número de «Notificaciones» en el menú."""
    if not hasattr(request, '_notificaciones_sin_leer'):
        from .reglas import de_usuario
        request._notificaciones_sin_leer = de_usuario(usuario).filter(leida=False).count()
    return request._notificaciones_sin_leer


def sin_leer(request):
    """La cantidad de notificaciones sin leer, para el número de la campanita del menú."""
    usuario = getattr(request, 'usuario', None) or get_usuario_actual(request)
    if not usuario:
        return {}
    return {'notificaciones_sin_leer': contar(request, usuario)}
