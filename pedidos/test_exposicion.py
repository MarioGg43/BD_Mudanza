"""El comando que carga los datos para mostrar el sistema en vivo (preparar_exposicion)."""
import io

from django.core.management import call_command
from django.test import TestCase

from usuarios.models import DiaSinServicio, Pedido, Usuario

DOMINIO = '@expo.mudanzassalta.com.ar'


class PrepararExposicionTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('init_data', stdout=io.StringIO())

    def cargar(self, *args):
        salida = io.StringIO()
        call_command('preparar_exposicion', *args, stdout=salida)
        return salida.getvalue()

    def test_carga_lo_que_se_muestra_y_se_puede_repetir(self):
        for _ in range(2):  # el jueves se vuelve a correr: no se duplica nada
            salida = self.cargar()
            pedidos = Pedido.objects.filter(idUsuario__Correo__endswith=DOMINIO)
            self.assertEqual(Usuario.objects.filter(Correo__endswith=DOMINIO).count(), 5)
            self.assertEqual(sum(p.en_curso for p in pedidos), 1)
            self.assertEqual(pedidos.filter(estado='Pendiente').count(), 3)
            self.assertTrue(pedidos.filter(personal__Tarea='Carga').exists())
            self.assertTrue(pedidos.filter(personal__Tarea='Descarga').exists())
            self.assertTrue(Usuario.objects.get(DNI=44777888).suspendido)
            self.assertEqual(DiaSinServicio.objects.count(), 3)
            self.assertIn('Datos de la exposición cargados', salida)
        # ninguna fecha de pedido queda después de su mudanza
        for p in pedidos:
            self.assertLessEqual(p.Fecha_pedido, p.fecha_servicio, p)

    def test_borrar_saca_solo_lo_suyo(self):
        antes = Pedido.objects.count()
        self.cargar()
        self.cargar('--borrar')
        self.assertEqual(Pedido.objects.count(), antes)
        self.assertFalse(Usuario.objects.filter(Correo__endswith=DOMINIO).exists())
        self.assertFalse(Usuario.objects.get(DNI=44777888).suspendido)
        self.assertFalse(DiaSinServicio.objects.exists())
