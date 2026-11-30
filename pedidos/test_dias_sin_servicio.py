"""Días sin servicio: los días que la empresa no trabaja. No se toman mudanzas esos días, en el
calendario salen en gris, y no se puede cerrar un día que ya tiene mudanzas."""
import json
from datetime import time, timedelta

from django.utils import timezone

from pedidos import reglas
from pedidos.test_vistas import ADMIN, CLIENTE, BaseVistas
from usuarios.models import DiaSinServicio, Objeto, Usuario


class DiasSinServicioTest(BaseVistas):
    def setUp(self):
        self.admin = Usuario.objects.get(DNI=ADMIN)

    def dia(self, n):
        return timezone.localdate() + timedelta(days=n)

    def registrar(self, dias, hora=time(9, 0)):
        return reglas.registrar_pedido(
            self.cliente, self.dia(dias), hora, 'Av. Belgrano 100, Salta', 'Mitre 50, Cerrillos', self.local.pk,
            'AD-321-JK', [{'objeto': Objeto.objects.get(nom_objeto='Cajas'), 'cantidad': 2, 'fragil': False}])

    def test_no_se_toman_mudanzas_esos_dias(self):
        reglas.cerrar_dias(self.admin, self.dia(5), self.dia(7), 'Vacaciones')
        for n in (5, 6, 7):
            with self.subTest(dia=n), self.assertRaises(reglas.ErrorPedido) as ctx:
                self.registrar(n)
            self.assertEqual(ctx.exception.errores['fecha_servicio'],
                             f'El {self.dia(n):%d/%m} la empresa no trabaja (Vacaciones). Elegí otro día.')
        self.registrar(4)
        self.registrar(8)

    def test_tampoco_se_reprograma_a_un_dia_cerrado(self):
        p = self.registrar(3)
        reglas.cerrar_dias(self.admin, self.dia(10), None, 'Día libre')
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.reprogramar(p.pk, self.admin, self.dia(10), time(9, 0), 'AD-321-JK', 'Pedido del cliente')
        self.assertIn('la empresa no trabaja (Día libre)', ctx.exception.errores['fecha_servicio'])

    def test_no_se_cierra_un_dia_que_ya_tiene_mudanzas(self):
        p = self.registrar(5, time(10, 30))
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.cerrar_dias(self.admin, self.dia(4), self.dia(6), 'Vacaciones')
        self.assertEqual(ctx.exception.errores['desde'],
                         f'Esos días ya hay mudanzas: N° {p.pk} ({self.dia(5):%d/%m} 10:30). Reprogramalas o anulalas '
                         'y después cerrá los días.')
        self.assertFalse(DiaSinServicio.objects.exists())
        # anulada, ya no molesta
        reglas.anular(p.pk, self.admin, 'Pedido del cliente')
        reglas.cerrar_dias(self.admin, self.dia(4), self.dia(6), 'Vacaciones')

    def test_lo_que_no_se_puede(self):
        reglas.cerrar_dias(self.admin, self.dia(10), self.dia(12), 'Vacaciones')
        casos = [
            ((self.dia(-1), None, 'Día libre'), 'desde', 'No se puede cerrar un día que ya pasó.'),
            ((self.dia(5), self.dia(3), 'Día libre'), 'hasta', '«Hasta» no puede ser antes que «Desde».'),
            ((self.dia(1), self.dia(70), 'Vacaciones'), 'hasta', 'Se pueden cerrar hasta 60 días seguidos.'),
            ((self.dia(2), None, '...'), 'motivo', 'Escribí el motivo con palabras, por ejemplo: Día libre.'),
            ((self.dia(11), self.dia(14), 'Feriado'), 'desde', f'Ya está cerrado del {self.dia(10):%d/%m} al '
                                                               f'{self.dia(12):%d/%m} (Vacaciones). Elegí otros días.'),
        ]
        for datos, campo, mensaje in casos:
            with self.subTest(mensaje), self.assertRaises(reglas.ErrorPedido) as ctx:
                reglas.cerrar_dias(self.admin, *datos)
            self.assertEqual(ctx.exception.errores[campo], mensaje)

    def test_volver_a_abrir(self):
        c = reglas.cerrar_dias(self.admin, self.dia(3), None, 'Día libre')
        reglas.abrir_dias(c.pk)
        self.registrar(3)
        # uno que ya pasó queda como registro
        viejo = DiaSinServicio.objects.create(desde=self.dia(-5), hasta=self.dia(-4), motivo='Feriado', usuario=self.admin)
        with self.assertRaisesMessage(reglas.ErrorPedido, 'Esos días ya pasaron: quedan como registro.'):
            reglas.abrir_dias(viejo.pk)

    def test_el_calendario_del_pedido_los_muestra_en_gris(self):
        reglas.cerrar_dias(self.admin, self.dia(5), self.dia(6), 'Vacaciones')
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/nuevo/')
        attrs = r.context['form'].fields['fecha_servicio'].widget.attrs
        self.assertEqual(json.loads(attrs['data-cerrados']),
                         {self.dia(5).isoformat(): 'Vacaciones', self.dia(6).isoformat(): 'Vacaciones'})
        self.assertIn(f'del {self.dia(5):%d/%m} al {self.dia(6):%d/%m} (Vacaciones)', attrs['data-cerrados-texto'])
        self.assertContains(r, 'data-cerrados=')

    def test_la_pantalla_cierra_y_abre(self):
        self.entrar(ADMIN)
        r = self.client.get('/dias-sin-servicio/')
        self.assertContains(r, 'La empresa trabaja todos los días')
        r = self.client.post('/dias-sin-servicio/', {'desde': self.dia(3).isoformat(), 'hasta': '', 'motivo': 'Día libre'})
        self.assertRedirects(r, '/dias-sin-servicio/')
        c = DiaSinServicio.objects.get()
        self.assertEqual((c.desde, c.hasta, c.motivo, c.usuario), (self.dia(3), self.dia(3), 'Día libre', self.admin))
        r = self.client.get('/dias-sin-servicio/')
        self.assertContains(r, 'Día libre')
        self.assertContains(r, f'action="/dias-sin-servicio/{c.pk}/abrir/"')
        # el tablero lo avisa y tiene el acceso
        r = self.client.get('/tablero/')
        self.assertContains(r, 'Días sin servicio:')
        self.assertContains(r, f'el {self.dia(3):%d/%m}')
        self.client.post(f'/dias-sin-servicio/{c.pk}/abrir/')
        self.assertFalse(DiaSinServicio.objects.exists())

    def test_la_pantalla_muestra_los_errores(self):
        self.entrar(ADMIN)
        r = self.client.post('/dias-sin-servicio/', {'desde': self.dia(3).isoformat(), 'motivo': '....'})
        self.assertContains(r, 'Escribí el motivo con palabras')
        self.assertFalse(DiaSinServicio.objects.exists())

    def test_el_cliente_no_cierra_dias(self):
        self.entrar(CLIENTE)
        self.assertEqual(self.client.get('/dias-sin-servicio/').status_code, 403)
