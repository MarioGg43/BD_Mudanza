"""Suspensión de un empleado: por unos días (se levanta sola) o hasta que el administrador la levante.
Mientras dura no puede entrar (ve un cartel con el motivo), si estaba adentro lo saca, y no se le
asignan mudanzas en esos días. No es la baja: sigue activo."""
import io
from datetime import time, timedelta

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from pedidos import reglas
from usuarios import operaciones
from usuarios.models import Objeto, Pedido, Servicio, Usuario

ADMIN, CHOFER, AYUDANTE, CLIENTE = 35123456, 40987654, 38999888, 29876543


class BaseSuspension(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('init_data', stdout=io.StringIO())
        cls.admin = Usuario.objects.get(DNI=ADMIN)

    def setUp(self):
        Usuario.objects.filter(DNI__in=[CHOFER, AYUDANTE]).update(DebeCambiarClave=False)
        self.chofer = Usuario.objects.get(DNI=CHOFER)

    def hoy(self, dias=0):
        return timezone.localdate() + timedelta(days=dias)

    def entrar(self, dni):
        self.client.cookies.clear()  # una sesión nueva, aunque la anterior se haya cerrado
        s = self.client.session
        s['usuario_dni'] = dni
        s['usuario_rol'] = Usuario.objects.get(DNI=dni).idRol.nom_rol
        s.save()

    def suspender(self, dni=CHOFER, **datos):
        self.entrar(ADMIN)
        base = {'modo': 'dias', 'hasta': self.hoy(3).isoformat(), 'motivo': 'Faltas sin aviso.'}
        base.update(datos)
        return self.client.post(f'/usuarios/{dni}/suspender/', base)

    def login(self):
        self.client.get('/logout/')
        return self.client.post('/login/', {'usuario': 'fernandezl', 'clave': 'Usuario123!'})

    def pedido(self, dias):
        cliente = Usuario.objects.get(DNI=CLIENTE)
        return reglas.registrar_pedido(
            cliente, self.hoy(dias), time(9, 0), 'Av. Belgrano 100, Salta', 'Mitre 50, Cerrillos',
            Servicio.objects.get(Tipo_servicio='Mudanza local').pk, 'AD-321-JK',
            [{'objeto': Objeto.objects.get(nom_objeto='Cajas'), 'cantidad': 2, 'fragil': False}])


class SuspenderTest(BaseSuspension):
    def test_con_fecha_no_puede_entrar_y_ve_el_cartel_con_el_motivo(self):
        r = self.suspender()
        self.assertEqual(r.json(), {'ok': True})
        u = Usuario.objects.get(DNI=CHOFER)
        self.assertTrue(u.Activo)                                   # no es la baja
        self.assertTrue(u.suspendido)
        self.assertEqual(u.SuspendidoHasta, self.hoy(3))
        r = self.login()
        self.assertContains(r, 'id="cartelBloqueo"')
        self.assertContains(r, 'Tu cuenta está suspendida')
        self.assertContains(r, f'hasta el {self.hoy(3):%d/%m/%Y} inclusive')
        self.assertContains(r, 'Faltas sin aviso.')
        self.assertNotIn('usuario_dni', self.client.session)

    def test_la_suspension_con_fecha_termina_sola(self):
        Usuario.objects.filter(DNI=CHOFER).update(SuspendidoDesde=timezone.now() - timedelta(days=5),
                                                  SuspendidoHasta=self.hoy(-1), MotivoSuspension='Faltas sin aviso.')
        self.assertFalse(Usuario.objects.get(DNI=CHOFER).suspendido)
        self.assertRedirects(self.login(), '/portal/', fetch_redirect_response=False)

    def test_el_ultimo_dia_todavia_esta_suspendido(self):
        Usuario.objects.filter(DNI=CHOFER).update(SuspendidoDesde=timezone.now() - timedelta(days=2),
                                                  SuspendidoHasta=self.hoy(), MotivoSuspension='Faltas sin aviso.')
        self.assertContains(self.login(), 'Tu cuenta está suspendida')

    def test_hasta_que_la_levante_y_despues_entra(self):
        self.suspender(modo='indefinida', hasta='')
        u = Usuario.objects.get(DNI=CHOFER)
        self.assertIsNone(u.SuspendidoHasta)
        self.assertEqual(u.suspension_texto, 'hasta que el administrador la levante')
        self.assertContains(self.login(), 'hasta que el administrador la levante')
        self.entrar(ADMIN)
        r = self.client.post(f'/usuarios/{CHOFER}/levantar-suspension/')
        self.assertEqual(r.json(), {'ok': True})
        self.assertIsNone(Usuario.objects.get(DNI=CHOFER).SuspendidoDesde)
        self.assertRedirects(self.login(), '/portal/', fetch_redirect_response=False)

    def test_si_estaba_adentro_lo_saca_y_le_dice_por_que(self):
        operaciones.suspender(self.admin, self.chofer, self.hoy(2), 'Llegadas tarde reiteradas.')
        self.entrar(CHOFER)
        r = self.client.get('/portal/')
        self.assertRedirects(r, '/login/', fetch_redirect_response=False)
        r = self.client.get('/login/')
        self.assertContains(r, 'Tu cuenta está suspendida')
        self.assertContains(r, 'Llegadas tarde reiteradas.')
        self.assertNotContains(self.client.get('/login/'), 'id="cartelBloqueo"')   # el cartel sale una sola vez

    def test_lo_que_no_se_puede(self):
        casos = [
            (self.admin, {}, 'No podés suspenderte a vos mismo.'),
            (Usuario.objects.get(DNI=CLIENTE), {}, 'A un cliente no se lo suspende: si hace falta, se lo da de baja.'),
            (self.chofer, {'hasta': self.hoy(-1)}, 'La fecha de fin no puede ser de un día que ya pasó.'),
            (self.chofer, {'hasta': self.hoy(400)}, 'Una suspensión con fecha puede durar hasta un año.'),
            (self.chofer, {'motivo': '....'}, 'Escribí el motivo con palabras (al menos 5 letras).'),
            (self.chofer, {'motivo': 'aaaaaa'}, 'Escribí el motivo con palabras (al menos 5 letras).'),
        ]
        for usuario, cambios, mensaje in casos:
            datos = {'hasta': self.hoy(3), 'motivo': 'Faltas sin aviso.'}
            datos.update(cambios)
            with self.subTest(mensaje), self.assertRaises(operaciones.ErrorUsuario) as ctx:
                operaciones.suspender(self.admin, usuario, **datos)
            self.assertIn(mensaje, str(ctx.exception))
        Usuario.objects.filter(DNI=CHOFER).update(Activo=False)
        with self.assertRaisesMessage(operaciones.ErrorUsuario, 'Esa cuenta está dada de baja: no hace falta suspenderla.'):
            operaciones.suspender(self.admin, Usuario.objects.get(DNI=CHOFER), self.hoy(3), 'Faltas sin aviso.')

    def test_sin_fecha_elegida_pide_hasta_que_dia(self):
        r = self.suspender(hasta='')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], 'Elegí hasta qué día dura la suspensión.')

    def test_si_tiene_mudanzas_en_esos_dias_hay_que_reasignarlas_antes(self):
        p = self.pedido(1)
        reglas.asignar_personal(p.pk, self.chofer.pk)
        r = self.suspender()
        self.assertEqual(r.status_code, 400)
        self.assertIn(f'Tiene mudanzas asignadas en esos días: N° {p.pk} ({self.hoy(1):%d/%m})', r.json()['error'])
        self.assertFalse(Usuario.objects.get(DNI=CHOFER).suspendido)
        # si la mudanza es después de la suspensión, se puede
        self.assertEqual(self.suspender(hasta=self.hoy(0).isoformat()).json(), {'ok': True})

    def test_no_se_le_asignan_mudanzas_mientras_dura(self):
        operaciones.suspender(self.admin, self.chofer, self.hoy(3), 'Faltas sin aviso.')
        dentro, despues = self.pedido(2), self.pedido(5)
        self.assertNotIn(self.chofer, reglas.personal_libre(dentro, reglas.ROL_CHOFER))
        self.assertIn(self.chofer, reglas.personal_libre(despues, reglas.ROL_CHOFER))
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.asignar_personal(dentro.pk, self.chofer.pk)
        self.assertIn('chofer', ctx.exception.errores)
        reglas.asignar_personal(despues.pk, self.chofer.pk)

    def test_la_pantalla_de_usuarios_muestra_la_suspension(self):
        self.entrar(ADMIN)
        r = self.client.get('/panel/')
        self.assertContains(r, f"abrirModalSuspender('{CHOFER}'")
        self.assertNotContains(r, f"abrirModalSuspender('{CLIENTE}'")      # a un cliente no
        self.assertNotContains(r, f"abrirModalSuspender('{ADMIN}'")        # ni a uno mismo
        self.assertContains(r, 'id="modalSuspender"')
        operaciones.suspender(self.admin, self.chofer, self.hoy(3), 'Faltas sin aviso.')
        r = self.client.get('/panel/')
        self.assertContains(r, 'estado-suspendido')
        self.assertContains(r, f"levantarSuspension('{CHOFER}'")
        self.assertContains(r, f'Suspensión hasta el {self.hoy(3):%d/%m/%Y} inclusive')

    def test_quien_no_puede_dar_bajas_no_suspende(self):
        self.entrar(AYUDANTE)
        r = self.client.post(f'/usuarios/{CHOFER}/suspender/', {'modo': 'indefinida', 'motivo': 'Faltas sin aviso.'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Usuario.objects.get(DNI=CHOFER).suspendido)


class SuspensionEnReactTest(BaseSuspension):
    """React entra por la API: la suspensión vale igual."""

    def test_no_entra_y_el_token_deja_de_servir(self):
        r = self.client.post('/api/auth/login', {'usuario': str(CHOFER), 'clave': 'Usuario123!'},
                             content_type='application/json')
        token = {'HTTP_AUTHORIZATION': 'Bearer ' + r.json()['token']}
        self.assertEqual(self.client.get('/api/portal', **token).status_code, 200)
        operaciones.suspender(self.admin, self.chofer, self.hoy(2), 'Faltas sin aviso.')
        self.assertEqual(self.client.get('/api/portal', **token).status_code, 401)
        r = self.client.post('/api/auth/login', {'usuario': str(CHOFER), 'clave': 'Usuario123!'},
                             content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assertIn('Tu cuenta está suspendida', r.json()['error'])
        self.assertIn('Motivo: Faltas sin aviso.', r.json()['error'])
        self.assertEqual(r.json()['errores']['cartel']['tipo'], 'suspension')
