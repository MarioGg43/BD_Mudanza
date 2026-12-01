"""El menú de arriba del personal (_menu_personal.html): las secciones con sus opciones, cada opción solo si el
rol tiene el permiso, y el número de lo pendiente al lado. Al tocar una sección se despliegan sus opciones
debajo. Una sección que para ese rol tiene una sola opción va como enlace directo (no tiene sentido desplegar
una lista de una cosa)."""
from django.urls import reverse


def _opcion(texto, nombre_url, icono, activo, numero=0, rojo=False):
    return {'texto': texto, 'url': reverse(nombre_url), 'icono': icono, 'activo': bool(activo),
            'numero': numero or 0, 'rojo': rojo}


def secciones(permisos, ruta, vista, numeros):
    """[{clave, nombre, opciones, activo, numero, rojo}] de las secciones que ve este rol, en orden.
    `numeros`: {'notificaciones', 'pedidos', 'materiales'} con lo pendiente de cada cosa."""
    def puede(*codigos):
        return all(c in permisos for c in codigos)

    def alguno(*codigos):
        return any(c in permisos for c in codigos)

    todas = [
        ('principal', 'Principal', [
            puede('PED_GESTIONAR', 'PED_CONSULTAR') and _opcion('Tablero', 'tablero', 'bi-speedometer2', vista == 'tablero'),
            _opcion('Notificaciones', 'notificaciones_bandeja', 'bi-bell',
                    '/notificaciones/' in ruta and vista != 'notificaciones_configuracion',
                    numeros.get('notificaciones'), rojo=True),
        ]),
        ('operacion', 'Operación', [
            puede('PED_CONSULTAR') and _opcion('Pedidos', 'pedidos_lista', 'bi-box-seam', '/pedidos/' in ruta,
                                               numeros.get('pedidos')),
            puede('PED_GESTIONAR') and _opcion('Días sin servicio', 'dias_sin_servicio', 'bi-calendar-x',
                                               vista == 'dias_sin_servicio'),
            puede('MUDANZAS_OPERAR') and _opcion('Portal del personal', 'usuario_portal', 'bi-person-badge',
                                                 ruta.startswith('/portal/')),
        ]),
        ('catalogo', 'Catálogo', [
            puede('VEH_GESTIONAR') and _opcion('Vehículos', 'lista_vehiculos', 'bi-truck', '/vehiculos/' in ruta),
            puede('SRV_GESTIONAR') and _opcion('Servicios', 'servicios_lista', 'bi-tags', '/servicios/' in ruta),
            puede('OBJ_GESTIONAR') and _opcion('Objetos', 'objetos_lista', 'bi-archive', '/objetos/' in ruta),
            puede('MAT_GESTIONAR') and _opcion('Materiales', 'materiales_lista', 'bi-boxes', '/materiales/' in ruta,
                                               numeros.get('materiales')),
        ]),
        ('analisis', 'Análisis', [
            alguno('REP_CONSULTAR', 'REP_FINANZAS') and _opcion('Reportes', 'reportes_indice', 'bi-bar-chart-line',
                                                               '/reportes/' in ruta),
            puede('AUD_CONSULTAR') and _opcion('Auditoría', 'auditoria_lista', 'bi-clock-history', '/auditoria/' in ruta),
        ]),
        ('seguridad', 'Seguridad', [
            puede('USR_CONSULTAR') and _opcion('Usuarios', 'admin_dashboard', 'bi-people',
                                               vista in ('admin_dashboard', 'mudanzas_empleado')),
            puede('ROL_GESTIONAR') and _opcion('Roles', 'roles_lista', 'bi-shield-lock', '/roles/' in ruta),
            puede('CFG_GESTIONAR') and _opcion('Umbrales de alertas', 'notificaciones_configuracion', 'bi-sliders',
                                               vista == 'notificaciones_configuracion'),
        ]),
    ]
    resultado = []
    for clave, nombre, opciones in todas:
        opciones = [o for o in opciones if o]
        if not opciones:
            continue
        resultado.append({'clave': clave, 'nombre': nombre, 'opciones': opciones,
                          'activo': any(o['activo'] for o in opciones),
                          'numero': sum(o['numero'] for o in opciones),
                          'rojo': any(o['rojo'] and o['numero'] for o in opciones)})
    return resultado
