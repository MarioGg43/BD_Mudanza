"""Las mudanzas realizadas: el empleado las ve en su portal, el administrador las ve por empleado, y
«realizadas esta semana» es un número que se toca y lleva a esas mudanzas."""
from datetime import datetime, time, timedelta

from django.utils import timezone

from pedidos import reglas
from pedidos.test_vistas import ADMIN, CHOFER, BaseVistas
from usuarios.models import Pedido, Usuario

AYUDANTE = 38999888


class HistorialTest(BaseVistas):
    def setUp(self):
        hoy = timezone.localdate()
        self.chofer = Usuario.objects.get(DNI=CHOFER)
        self.ayudante = Usuario.objects.get(DNI=AYUDANTE)
        Usuario.objects.filter(DNI__in=[CHOFER, AYUDANTE]).update(DebeCambiarClave=False)
        # una de esta semana (hoy), con la hora real, y una de hace dos meses
        self.esta = self.terminada(hoy, carga=True)
        self.vieja = self.terminada(hoy - timedelta(days=60), patente='AE-123-CD')

    def terminada(self, dia, patente='AD-321-JK', carga=False):
        p = self.pedido_de(self.cliente, dias=3, patente=patente)
        reglas.asignar_personal(p.pk, self.chofer.pk, [self.ayudante.pk], {self.ayudante.pk: 'Carga' if carga else 'Completa'})
        inicio = timezone.make_aware(datetime.combine(dia, time(9, 0)))
        Pedido.objects.filter(pk=p.pk).update(fecha_servicio=dia, estado=Pedido.FINALIZADO, inicio_real=inicio,
                                              fin_real=inicio + timedelta(hours=4, minutes=20))
        return Pedido.objects.get(pk=p.pk)

    def test_el_empleado_ve_sus_mudanzas_hechas(self):
        self.entrar(CHOFER)
        r = self.client.get('/portal/mis-mudanzas/')
        self.assertEqual([p.pk for p in r.context['mudanzas']], [self.esta.pk, self.vieja.pk])
        self.assertEqual(r.context['periodos'], [('semana', 'Esta semana', 1), ('mes', 'Este mes', 1), ('todas', 'Todas', 2)])
        self.assertContains(r, 'Mis mudanzas realizadas')
        self.assertContains(r, '4 h 20 min')                    # lo que duró de verdad
        r = self.client.get('/portal/mis-mudanzas/?periodo=semana')
        self.assertEqual([p.pk for p in r.context['mudanzas']], [self.esta.pk])

    def test_quien_solo_cargo_ve_su_parte(self):
        self.entrar(AYUDANTE)
        r = self.client.get('/portal/mis-mudanzas/?periodo=semana')
        self.assertContains(r, 'Ayudante de carga, solo carga')
        self.assertContains(r, '3 h')                           # su parte de la mudanza local (10 h)
        self.assertContains(r, 'estimado')

    def test_el_portal_cuenta_las_de_esta_semana_y_lleva_a_ellas(self):
        self.entrar(CHOFER)
        r = self.client.get('/portal/')
        self.assertEqual(r.context['semana'], 1)
        self.assertContains(r, 'href="/portal/mis-mudanzas/?periodo=semana"')
        self.assertContains(r, 'realizada esta semana')

    def test_el_administrador_ve_las_de_cada_empleado(self):
        self.entrar(ADMIN)
        r = self.client.get(f'/usuarios/{CHOFER}/mudanzas/')
        self.assertEqual(len(r.context['mudanzas']), 2)
        self.assertContains(r, 'Fernandez, Luciana')
        self.assertContains(r, f'href="/pedidos/{self.esta.pk}/"')
        self.assertContains(self.client.get('/panel/'), f'href="/usuarios/{CHOFER}/mudanzas/"')

    def test_el_tablero_cuenta_las_de_esta_semana(self):
        self.entrar(ADMIN)
        r = self.client.get('/tablero/')
        self.assertEqual(r.context['realizadas_semana'], 1)
        lunes = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
        self.assertContains(r, f'?estado=Finalizado&amp;desde={lunes:%Y-%m-%d}&amp;hasta={timezone.localdate():%Y-%m-%d}')
        lista = self.client.get(f'/pedidos/?estado=Finalizado&desde={lunes:%Y-%m-%d}&hasta={timezone.localdate():%Y-%m-%d}')
        self.assertEqual([p.pk for p in lista.context['pagina']], [self.esta.pk])

    def test_un_empleado_no_ve_el_de_otro(self):
        self.entrar(AYUDANTE)
        self.assertEqual(self.client.get(f'/usuarios/{CHOFER}/mudanzas/').status_code, 403)
