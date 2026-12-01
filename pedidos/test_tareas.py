"""La tarea de cada ayudante: la mudanza completa, solo la carga (la primera parte, en el origen) o
solo la descarga (la última, en el destino). Quien solo carga a la mañana puede ir a otra mudanza a
la tarde. El chofer siempre hace la mudanza completa porque maneja el camión."""
from datetime import time, timedelta

from django.utils import timezone

from pedidos import reglas
from pedidos.test_vistas import ADMIN, CHOFER, BaseVistas
from usuarios.models import Objeto, PersonalPedido, Rol, Usuario
from usuarios.utils import hash_password

AYUDANTE = 38999888


class TareasTest(BaseVistas):
    def setUp(self):
        self.dia = timezone.localdate() + timedelta(days=2)
        # Mudanza local: 10 horas, de 9:00 a 19:00; la carga son las 3 primeras y la descarga las 3 últimas
        self.manana = self.pedido(time(9, 0), 'AD-321-JK')
        self.chofer = Usuario.objects.get(DNI=CHOFER)
        self.ayudante = Usuario.objects.get(DNI=AYUDANTE)
        Usuario.objects.filter(DNI__in=[CHOFER, AYUDANTE]).update(DebeCambiarClave=False)
        self.chofer2 = Usuario.objects.create(
            DNI=33444555, Nombre='Mario', Apellido='Quispe', Correo='mario.quispe@ejemplo.com',
            NombreUsuario='quispem', Clave=hash_password('Usuario123!'), DebeCambiarClave=False,
            idRol=Rol.objects.get(nom_rol='Chofer'))

    def pedido(self, hora, patente):
        return reglas.registrar_pedido(
            self.cliente, self.dia, hora, 'Av. Belgrano 100, Salta', 'Mitre 50, Cerrillos', self.local.pk, patente,
            [{'objeto': Objeto.objects.get(nom_objeto='Cajas'), 'cantidad': 2, 'fragil': False}])

    def test_la_parte_de_cada_tarea(self):
        inicio = self.manana.inicio
        h = timedelta(hours=1)
        self.assertEqual(reglas.ventana(inicio, 10, 'Completa'), (inicio, inicio + 10 * h))
        self.assertEqual(reglas.ventana(inicio, 10, 'Carga'), (inicio, inicio + 3 * h))
        self.assertEqual(reglas.ventana(inicio, 10, 'Descarga'), (inicio + 7 * h, inicio + 10 * h))
        self.assertEqual(reglas.horas_de_tarea(5), 2)    # un flete: la mitad
        self.assertEqual(reglas.horas_de_tarea(1), 1)    # nunca menos de una hora

    def test_quien_solo_carga_a_la_manana_va_a_otra_a_la_tarde(self):
        reglas.asignar_personal(self.manana.pk, self.chofer.pk, [self.ayudante.pk], {self.ayudante.pk: 'Carga'})
        tarde = self.pedido(time(13, 0), 'AE-123-CD')
        # la de la tarde empieza a las 13: la carga de la mañana terminó a las 12
        self.assertIn(self.ayudante, reglas.personal_libre(tarde, reglas.ROL_AYUDANTE))
        reglas.asignar_personal(tarde.pk, self.chofer2.pk, [self.ayudante.pk])
        self.assertEqual(tarde.personal.get(idUsuario=self.ayudante).Tarea, 'Completa')

    def test_con_la_mudanza_completa_no_puede_ir_a_otra(self):
        reglas.asignar_personal(self.manana.pk, self.chofer.pk, [self.ayudante.pk])
        tarde = self.pedido(time(13, 0), 'AE-123-CD')
        self.assertNotIn(self.ayudante, reglas.personal_libre(tarde, reglas.ROL_AYUDANTE))
        # pero sí para descargar al final de la otra (de 19:00 a 23:00: ya terminó la de la mañana)
        libres = {a.pk: a.tareas_libres for a in reglas.ayudantes_libres(tarde)}
        self.assertEqual(libres[self.ayudante.pk], ['Descarga'])
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.asignar_personal(tarde.pk, self.chofer2.pk, [self.ayudante.pk], {self.ayudante.pk: 'Completa'})
        self.assertEqual(ctx.exception.errores['ayudantes'],
                         'Lucas Romero no está libre para «Mudanza completa»: tiene otra mudanza que se cruza. '
                         'Puede hacer «Solo descarga».')
        reglas.asignar_personal(tarde.pk, self.chofer2.pk, [self.ayudante.pk], {self.ayudante.pk: 'Descarga'})

    def test_una_tarea_que_no_existe(self):
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.asignar_personal(self.manana.pk, self.chofer.pk, [self.ayudante.pk], {self.ayudante.pk: 'Manejar'})
        self.assertIn('Elegí la tarea de cada ayudante', ctx.exception.errores['ayudantes'])

    def test_la_pantalla_deja_elegir_la_tarea_y_se_ve_en_el_detalle_y_el_portal(self):
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.manana.pk}/asignar/')
        self.assertContains(r, 'El chofer hace la mudanza completa')
        self.assertContains(r, f'name="tarea_{self.ayudante.pk}"')
        self.assertContains(r, '>Solo carga (09:00 a 12:00)</option>')
        self.assertContains(r, '>Solo descarga (16:00 a 19:00)</option>')
        r = self.client.post(f'/pedidos/{self.manana.pk}/asignar/', {
            'chofer': self.chofer.pk, 'ayudantes': [self.ayudante.pk], f'tarea_{self.ayudante.pk}': 'Carga'})
        self.assertRedirects(r, f'/pedidos/{self.manana.pk}/')
        self.assertEqual(PersonalPedido.objects.get(idPedido=self.manana, idUsuario=self.ayudante).Tarea, 'Carga')
        self.assertContains(self.client.get(f'/pedidos/{self.manana.pk}/'), 'solo carga')
        # al volver a la pantalla, queda elegida la que tiene
        r = self.client.get(f'/pedidos/{self.manana.pk}/asignar/')
        self.assertEqual(r.context['form'].fields[f'tarea_{self.ayudante.pk}'].initial, 'Carga')
        # el ayudante ve su tarea y su horario en el portal; el chofer lo ve en el equipo
        self.entrar(AYUDANTE)
        self.assertContains(self.client.get('/portal/'), 'Tu tarea: solo carga, de 09:00 a 12:00')
        self.entrar(CHOFER)
        self.assertContains(self.client.get('/portal/'), 'Lucas Romero (ayudante de carga, solo carga)')

    def test_al_reprogramar_cuenta_la_parte_de_cada_uno(self):
        # el ayudante solo carga a la tarde en otra mudanza: si la de la mañana pasa a la tarde, se cruza
        tarde = self.pedido(time(15, 0), 'AE-123-CD')
        reglas.asignar_personal(tarde.pk, self.chofer2.pk, [self.ayudante.pk], {self.ayudante.pk: 'Carga'})
        reglas.asignar_personal(self.manana.pk, self.chofer.pk, [self.ayudante.pk], {self.ayudante.pk: 'Carga'})
        admin = Usuario.objects.get(DNI=ADMIN)
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.reprogramar(self.manana.pk, admin, self.dia, time(14, 0), 'AD-321-JK', 'Pedido del cliente')
        self.assertIn('Lucas Romero', ctx.exception.errores['quitar_ocupados'])
        # a las 11 su carga es de 11 a 14 y la otra empieza a las 15: no se cruzan
        reglas.reprogramar(self.manana.pk, admin, self.dia, time(11, 0), 'AD-321-JK', 'Pedido del cliente')
        self.assertTrue(self.manana.personal.filter(idUsuario=self.ayudante).exists())


class EquipoMaximoTest(BaseVistas):
    """El equipo es de hasta 5 personas: el chofer y 4 ayudantes."""

    def setUp(self):
        self.p = self.pedido_de(self.cliente, dias=3)
        self.chofer = Usuario.objects.get(DNI=CHOFER)
        self.ayudantes = [Usuario.objects.create(
            DNI=42000000 + n, Nombre=f'Ayudante{"ABCDE"[n]}', Apellido='Prueba', Correo=f'ayudante{n}@ejemplo.com',
            NombreUsuario=f'pruebaa{n}', Clave=hash_password('Usuario123!'), DebeCambiarClave=False,
            idRol=Rol.objects.get(nom_rol='Ayudante de Carga')) for n in range(5)]

    def test_hasta_cuatro_ayudantes(self):
        self.assertEqual(reglas.MAX_AYUDANTES, 4)
        reglas.asignar_personal(self.p.pk, self.chofer.pk, [a.pk for a in self.ayudantes[:4]])
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.asignar_personal(self.p.pk, self.chofer.pk, [a.pk for a in self.ayudantes])
        self.assertEqual(ctx.exception.errores['ayudantes'], 'El equipo es de hasta 5 personas: el chofer y 4 ayudantes.')

    def test_la_pantalla_lo_dice_y_apaga_el_resto(self):
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.p.pk}/asignar/')
        self.assertContains(r, '(opcional, hasta 4: con el chofer, el equipo es de 5)')
        self.assertContains(r, 'data-max-ayudantes="4"')

    def test_un_solo_boton_para_asignar_en_el_detalle(self):
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertContains(r, 'Asignar personal para confirmar')
        self.assertContains(r, f'href="/pedidos/{self.p.pk}/asignar/"', count=1)
        # con el chofer asignado, arriba está «Confirmar» y abajo «Cambiar personal»
        reglas.asignar_personal(self.p.pk, self.chofer.pk)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertContains(r, 'Cambiar personal')
        self.assertContains(r, f'href="/pedidos/{self.p.pk}/asignar/"', count=1)
