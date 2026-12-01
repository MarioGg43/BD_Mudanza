"""Datos para mostrar el sistema en vivo, con las fechas calculadas desde el día en que se corre.

Carga lo que hace falta para recorrer las pantallas en una exposición:
- una mudanza en curso (el chofer ve «Terminamos») y otra de hoy que está por empezar («Empezamos»);
- pedidos de los próximos días: uno pendiente sin personal (para asignar el equipo, con las tareas
  y el tope de 5 personas), uno con chofer listo para confirmar, una mudanza nacional y una
  confirmada con ayudantes de «Solo carga» y «Solo descarga»;
- mudanzas terminadas en lo que va de la semana (el contador «realizadas esta semana»);
- los próximos feriados como días sin servicio;
- un ayudante suspendido por una semana (el cartel del login).

Los clientes son de prueba (correo @expo.mudanzassalta.com.ar, clave Demo2026!). Mientras corre no se
mandan correos. Conviene correrlo poco antes de exponer: la mudanza de hoy queda a una hora y media.

Uso:
    python manage.py preparar_exposicion           # saca lo que haya cargado antes y lo vuelve a cargar
    python manage.py preparar_exposicion --borrar  # saca solo lo que cargó este comando
"""
import os
from datetime import date, datetime, time, timedelta

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.test.utils import override_settings
from django.utils import timezone

from pedidos import reglas
from usuarios import operaciones
from usuarios.models import DiaSinServicio, Objeto, Pedido, Rol, Servicio, Usuario
from usuarios.utils import hash_password

DOMINIO = '@expo.mudanzassalta.com.ar'
CLAVE = 'Demo2026!'
CLIENTES = [  # DNI, apellido, nombre, teléfono
    (91000001, 'Quispe', 'Valeria', '387 4561201'),
    (91000002, 'Guanuco', 'Ramiro', '387 4561202'),
    (91000003, 'Cruz', 'Lorena', '387 4561203'),
    (91000004, 'Vilte', 'Esteban', '387 4561204'),
    (91000005, 'Tolaba', 'Marcela', '387 4561205'),
]
ADMIN = 35123456
LUCIANA, DIEGO, SOLEDAD = 40987654, 39111222, 32456789          # choferes
LUCAS, LAUTARO, CAMILA, TOMAS, MATIAS, FACUNDO = 38999888, 43333444, 44555666, 45111333, 45888999, 46222333
SUSPENDIDO = 44777888  # Nicolás Rojas
MOTIVO_SUSPENSION = 'Faltas sin aviso.'
FERIADOS = [((12, 8), 'Feriado: Inmaculada Concepción'), ((12, 25), 'Feriado: Navidad'), ((1, 1), 'Feriado: Año Nuevo')]


class Command(BaseCommand):
    help = 'Carga (o con --borrar saca) los datos para mostrar el sistema en vivo.'

    def add_arguments(self, parser):
        parser.add_argument('--borrar', action='store_true', help='Saca solo lo que cargó este comando.')

    def handle(self, *args, **opciones):
        # durante la carga no sale ningún correo (al confirmar un pedido, el sistema le escribe al cliente);
        # vale solo mientras corre el comando
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.dummy.EmailBackend'), transaction.atomic():
            sacados = self.borrar()
            if opciones['borrar']:
                self.stdout.write(self.style.SUCCESS(f'Listo: se sacaron {sacados} pedidos de la exposición, '
                                                     'sus clientes, los feriados y la suspensión de prueba.'))
                return
            self.cargar()

    # ------------------------------------------------------------------ sacar
    def borrar(self):
        clientes = Usuario.objects.filter(Correo__endswith=DOMINIO)
        pedidos = Pedido.objects.filter(idUsuario__in=clientes)
        n = pedidos.count()
        for p in pedidos:
            p.delete()
        clientes.delete()
        for (mes, dia), motivo in FERIADOS:
            DiaSinServicio.objects.filter(motivo=motivo, desde__month=mes, desde__day=dia).delete()
        Usuario.objects.filter(DNI=SUSPENDIDO, MotivoSuspension=MOTIVO_SUSPENSION).update(
            SuspendidoDesde=None, SuspendidoHasta=None, MotivoSuspension=None)
        return n

    # ------------------------------------------------------------------ cargar
    def cargar(self):
        ahora = timezone.localtime()
        hoy = ahora.date()
        call_command('personal_muestra', stdout=open(os.devnull, 'w'))  # suma el personal de muestra si falta
        admin = Usuario.objects.get(DNI=ADMIN)
        persona = {dni: Usuario.objects.get(DNI=dni) for dni in
                   (LUCIANA, DIEGO, LUCAS, LAUTARO, CAMILA, TOMAS, MATIAS, FACUNDO, SUSPENDIDO)}
        # Soledad Miranda es la tercera chofer de la base de la empresa; si no está, va Diego
        persona[SOLEDAD] = Usuario.objects.filter(DNI=SOLEDAD, Activo=True).first() or persona[DIEGO]

        # los próximos feriados primero: así los pedidos de prueba no caen en esos días
        for (mes, dia), motivo in FERIADOS:
            fecha = date(hoy.year + (1 if (mes, dia) < (hoy.month, hoy.day) else 0), mes, dia)
            if fecha > hoy and not reglas.cierre_del(fecha):
                reglas.cerrar_dias(admin, fecha, None, motivo)

        rol_cliente = Rol.objects.get(nom_rol='Cliente')
        clientes = [Usuario.objects.create(
            DNI=dni, Apellido=ape, Nombre=nom, Correo=f'{nom.lower()}.{ape.lower()}{DOMINIO}', Telefono=tel,
            NombreUsuario=f'{ape.lower()}{nom[0].lower()}.expo', Clave=hash_password(CLAVE), Activo=True,
            DebeCambiarClave=False, idRol=rol_cliente) for dni, ape, nom, tel in CLIENTES]
        servicio = {s.Tipo_servicio: s for s in Servicio.objects.filter(Activo=True)}
        objeto = {o.nom_objeto: o for o in Objeto.objects.filter(Activo=True)}

        def dia_libre(desde):
            """El primer día desde `desde` que la empresa trabaja."""
            d = desde
            while reglas.cierre_del(d):
                d += timedelta(days=1)
            return d

        def pedido(cliente, fecha, hora, origen, destino, tipo, preferido, items, adicionales=()):
            # el camión preferido si está libre en ese horario; si no, el primero libre
            libres = list(reglas.vehiculos_libres(reglas.inicio_de(fecha, hora), servicio[tipo].Duracion_horas)
                          .values_list('patente', flat=True))
            patente = preferido if preferido in libres else libres[0]
            return reglas.registrar_pedido(
                cliente, fecha, hora, origen, destino, servicio[tipo].pk, patente,
                [{'objeto': objeto[n], 'cantidad': c, 'fragil': f, 'observacion': obs} for n, c, f, obs in items],
                [servicio[a].pk for a in adicionales], por_la_empresa=True)

        def a_las(momento):
            """La hora redondeada a los 15 minutos (como la lista de horas del pedido)."""
            m = momento.replace(second=0, microsecond=0)
            return m - timedelta(minutes=m.minute % 15)

        casa = [('Heladera', 1, True, ''), ('Cama 2 plazas', 1, False, 'Se desarma'), ('Sillas', 6, False, ''),
                ('Mesa', 1, False, ''), ('Cajas', 25, False, ''), ('Televisor', 1, True, ''), ('Lavarropas', 1, False, '')]
        flete = [('Cajas', 12, False, ''), ('Escritorio', 1, False, ''), ('Sillón', 1, False, '')]
        resumen = []

        # 1) en curso: empezó hace un rato (el chofer ve «Terminamos»)
        inicio = a_las(ahora - timedelta(minutes=50))
        p = pedido(clientes[0], dia_libre(hoy + timedelta(days=1)), time(9, 0), 'Av. Belgrano 1250, Salta',
                   'Los Ceibos 340, Cerrillos, Salta', 'Mudanza local', 'AF-456-EF', casa[:5], ['Embalaje'])
        # el equipo y la confirmación, antes de pasarla a hoy: una mudanza que ya empezó no cambia el personal
        reglas.asignar_personal(p.pk, persona[DIEGO].pk, [persona[TOMAS].pk, persona[FACUNDO].pk],
                                {persona[FACUNDO].pk: 'Carga'})
        reglas.confirmar(p.pk)
        Pedido.objects.filter(pk=p.pk).update(fecha_servicio=inicio.date(), hora_servicio=inicio.time(),
                                              inicio_real=timezone.now() - timedelta(minutes=40),
                                              Fecha_pedido=hoy - timedelta(days=4))  # la pidió hace unos días
        resumen.append(f'N° {p.pk}: en curso desde las {inicio:%H:%M} (Diego Gutiérrez ve «Terminamos»)')

        # 2) hoy, en una hora y media: confirmada (Luciana ve «Empezamos» desde 2 horas antes)
        mas_tarde = a_las(ahora + timedelta(minutes=105))
        p = pedido(clientes[1], dia_libre(hoy + timedelta(days=1)), time(10, 0), 'Caseros 845, Salta',
                   'Av. Tavella 2100, Salta', 'Flete urbano', 'AE-123-CD', flete)
        Pedido.objects.filter(pk=p.pk).update(fecha_servicio=mas_tarde.date(), hora_servicio=mas_tarde.time(),
                                              Fecha_pedido=hoy - timedelta(days=3))
        reglas.asignar_personal(p.pk, persona[LUCIANA].pk, [persona[LUCAS].pk], {persona[LUCAS].pk: 'Carga'})
        reglas.confirmar(p.pk)
        resumen.append(f'N° {p.pk}: hoy {mas_tarde:%d/%m} a las {mas_tarde:%H:%M}, confirmada (Luciana Fernandez: «Empezamos»)')

        manana = dia_libre(hoy + timedelta(days=1))
        # 3) mañana, pendiente y sin personal: para asignar el equipo (tareas y tope de 5)
        p = pedido(clientes[2], manana, time(9, 0), 'Av. San Martín 1520, Salta', 'Güemes 230, Vaqueros, Salta',
                   'Mudanza local', 'AA123XR', casa + [('Otro', 1, False, 'Piano vertical — muy pesado')],
                   ['Embalaje', 'Desarmado y armado de muebles'])
        resumen.append(f'N° {p.pk}: {manana:%d/%m} 09:00, pendiente sin personal (asignar el equipo)')

        # 4) mañana a la tarde, con chofer: listo para confirmar
        p = pedido(clientes[3], manana, time(15, 0), 'Zuviría 455, Salta', 'Av. Bolivia 4800, Salta',
                   'Flete urbano', 'AD-321-JK', flete[:2])
        reglas.asignar_personal(p.pk, persona[SOLEDAD].pk)
        resumen.append(f'N° {p.pk}: {manana:%d/%m} 15:00, pendiente con chofer (listo para «Confirmar»)')

        # 5) una nacional, a Tucumán
        nacional = dia_libre(manana + timedelta(days=1))
        p = pedido(clientes[4], nacional, time(8, 0), 'Mitre 1180, Salta',
                   'Av. Mate de Luna 2450, San Miguel de Tucumán, Tucumán', 'Mudanza nacional', 'AE-123-CD', casa,
                   ['Embalaje'])
        resumen.append(f'N° {p.pk}: {nacional:%d/%m} 08:00, mudanza nacional a Tucumán (pendiente)')

        # 6) confirmada con las tres tareas (el portal muestra «Tu tarea»)
        tareas = dia_libre(nacional + timedelta(days=1))
        p = pedido(clientes[0], tareas, time(10, 0), 'Pellegrini 640, Salta', 'Los Lapachos 115, San Lorenzo, Salta',
                   'Mudanza local', 'AD-321-JK', casa)
        reglas.asignar_personal(p.pk, persona[LUCIANA].pk, [persona[LUCAS].pk, persona[CAMILA].pk, persona[LAUTARO].pk],
                                {persona[LUCAS].pk: 'Carga', persona[LAUTARO].pk: 'Descarga'})
        reglas.confirmar(p.pk)
        resumen.append(f'N° {p.pk}: {tareas:%d/%m} 10:00, confirmada: Lucas solo carga, Lautaro solo descarga, Camila completa')

        # 7) terminadas en lo que va de la semana (del lunes a ayer)
        lunes = hoy - timedelta(days=hoy.weekday())
        dia, n = lunes, 0
        equipos = [(LUCIANA, [LUCAS]), (SOLEDAD, [CAMILA, MATIAS]), (LUCIANA, [LAUTARO])]
        while dia < hoy:
            if not reglas.cierre_del(dia):
                chofer, ayudantes = equipos[n % len(equipos)]
                p = pedido(clientes[(n + 1) % len(clientes)], dia_libre(hoy + timedelta(days=30)), time(9, 0),
                           'Alvarado 951, Salta', 'Av. Paraguay 2300, Salta', 'Flete urbano', 'AA123XR', flete[:2])
                reglas.asignar_personal(p.pk, persona[chofer].pk, [persona[a].pk for a in ayudantes])
                reglas.confirmar(p.pk)
                empezo = timezone.make_aware(datetime.combine(dia, time(9, 10)))
                Pedido.objects.filter(pk=p.pk).update(
                    fecha_servicio=dia, hora_servicio=time(9, 0), estado=Pedido.FINALIZADO, Fecha_pedido=dia - timedelta(days=6),
                    inicio_real=empezo, fin_real=empezo + timedelta(hours=4, minutes=25))
                n += 1
            dia += timedelta(days=1)
        resumen.append(f'{n} mudanza{"s" if n != 1 else ""} terminada{"s" if n != 1 else ""} esta semana '
                       f'(desde el lunes {lunes:%d/%m})')

        # 8) un ayudante suspendido por una semana (Nicolás Rojas, clave Usuario123!: ve el cartel)
        operaciones.suspender(admin, persona[SUSPENDIDO], hoy + timedelta(days=7), MOTIVO_SUSPENSION)
        resumen.append(f'Nicolás Rojas suspendido hasta el {hoy + timedelta(days=7):%d/%m} («{MOTIVO_SUSPENSION}»)')
        resumen.append('Días sin servicio: ' + ', '.join(str(c) for c in reglas.proximos_cierres()))

        self.stdout.write(self.style.SUCCESS('Datos de la exposición cargados:'))
        for linea in resumen:
            self.stdout.write(f'  · {linea}')
