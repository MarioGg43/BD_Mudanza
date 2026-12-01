"""Avisos al cliente por WhatsApp con un toque: qué falta avisar, el enlace con el mensaje y el registro."""
from datetime import time, timedelta
from urllib.parse import unquote

from django.utils import timezone

from pedidos import reglas, whatsapp
from pedidos.test_vistas import ADMIN, CHOFER, CLIENTE, BaseVistas
from usuarios.models import AvisoWhatsapp, Usuario


class WhatsappTest(BaseVistas):
    def setUp(self):
        self.admin = Usuario.objects.get(DNI=ADMIN)
        Usuario.objects.filter(DNI=CLIENTE).update(Telefono='387 4112233')
        self.cliente.refresh_from_db()

    def confirmado(self, dias=3):
        p = self.pedido_de(self.cliente, dias=dias)
        reglas.asignar_personal(p.pk, Usuario.objects.get(DNI=CHOFER).pk)
        reglas.confirmar(p.pk)
        return p

    def falta(self, p):
        p.refresh_from_db()
        r = whatsapp.que_falta(p)
        return r and r[0]

    def test_un_pendiente_todavia_no_se_avisa(self):
        self.assertIsNone(self.falta(self.pedido_de(self.cliente, dias=3)))

    def test_confirmado_falta_la_confirmacion_y_despues_ya_no(self):
        p = self.confirmado()
        self.assertEqual(self.falta(p), 'Confirmación')
        url = whatsapp.enlace(p, 'Confirmación')
        self.assertTrue(url.startswith('https://wa.me/5493874112233?text='))
        texto = unquote(url.split('text=')[1])
        self.assertIn(f'Tu mudanza (pedido N° {p.pk}) quedó confirmada para el', texto)
        self.assertIn('Va Luciana con el vehículo AD-321-JK', texto)
        whatsapp.registrar(p.pk, 'Confirmación', self.admin)
        self.assertIsNone(self.falta(p))

    def test_el_dia_anterior_va_el_recordatorio(self):
        p = self.confirmado(dias=1)
        self.assertEqual(self.falta(p), 'Recordatorio')
        texto = whatsapp.mensaje(p, 'Recordatorio')
        self.assertIn('Te recordamos que mañana,', texto)
        self.assertIn('Origen 1', texto)

    def test_un_cambio_de_horario_se_avisa(self):
        p = self.confirmado()
        whatsapp.registrar(p.pk, 'Confirmación', self.admin)
        reglas.reprogramar(p.pk, self.admin, timezone.localdate() + timedelta(days=4), time(10, 0), 'AD-321-JK',
                           'Pedido del cliente')
        self.assertEqual(self.falta(p), 'Reprogramación')
        ultima = p.reprogramaciones.first()
        whatsapp.registrar(p.pk, 'Reprogramación', self.admin, ultima.pk)
        self.assertIsNone(self.falta(p))
        with self.assertRaises(reglas.ErrorPedido):
            whatsapp.registrar(p.pk, 'Reprogramación', self.admin)  # sin decir de qué cambio

    def test_sin_telefono_no_hay_enlace(self):
        Usuario.objects.filter(DNI=CLIENTE).update(Telefono=None)
        p = self.confirmado()
        p.idUsuario.refresh_from_db()
        self.assertEqual(whatsapp.enlace(p, 'Confirmación'), '')

    def test_el_tablero_y_el_detalle_muestran_lo_que_falta(self):
        p = self.confirmado()
        self.entrar(ADMIN)
        r = self.client.get('/tablero/')
        self.assertContains(r, 'Avisos por WhatsApp para mandar')
        self.assertContains(r, f'data-aviso-wa="/pedidos/{p.pk}/whatsapp/"')
        r = self.client.get(f'/pedidos/{p.pk}/')
        self.assertContains(r, 'Falta avisarle: confirmación.')
        # el botón anota el aviso
        r = self.client.post(f'/pedidos/{p.pk}/whatsapp/', {'tipo': 'Confirmación'})
        self.assertEqual(r.json(), {'ok': True})
        self.assertEqual(AvisoWhatsapp.objects.get().usuario, self.admin)
        self.assertNotContains(self.client.get('/tablero/'), 'Avisos por WhatsApp para mandar')
        self.assertContains(self.client.get(f'/pedidos/{p.pk}/'), 'Volver a mandar: confirmación')

    def test_el_cliente_no_anota_avisos(self):
        p = self.confirmado()
        self.entrar(CLIENTE)
        self.assertEqual(self.client.post(f'/pedidos/{p.pk}/whatsapp/', {'tipo': 'Confirmación'}).status_code, 403)
        self.assertNotContains(self.client.get(f'/pedidos/{p.pk}/'), 'WhatsApp al cliente')
