"""Fotos de la mudanza: quién las sube, qué se acepta, quién las ve y que el archivo no quede suelto."""
import os
import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone

from pedidos import fotos, reglas
from pedidos.test_vistas import ADMIN, CHOFER, CLIENTE, BaseVistas
from usuarios.models import FotoPedido, Pedido, Usuario

AYUDANTE = 38999888
JPG = b'\xff\xd8\xff\xe0' + b'\x00' * 300


def foto(contenido=JPG, nombre='foto.jpg'):
    return SimpleUploadedFile(nombre, contenido, content_type='image/jpeg')


class FotosTest(BaseVistas):
    def setUp(self):
        self.carpeta = tempfile.mkdtemp()
        self.ajuste = override_settings(MEDIA_ROOT=self.carpeta)
        self.ajuste.enable()
        Usuario.objects.filter(DNI__in=[CHOFER, AYUDANTE]).update(DebeCambiarClave=False)
        self.chofer = Usuario.objects.get(DNI=CHOFER)
        self.p = self.pedido_de(self.cliente, dias=3)
        reglas.asignar_personal(self.p.pk, self.chofer.pk, [Usuario.objects.get(DNI=AYUDANTE).pk])
        reglas.confirmar(self.p.pk)

    def tearDown(self):
        self.ajuste.disable()
        shutil.rmtree(self.carpeta, ignore_errors=True)

    def en_curso(self):
        hace_un_rato = timezone.localtime() - timedelta(hours=1)
        Pedido.objects.filter(pk=self.p.pk).update(fecha_servicio=hace_un_rato.date(), hora_servicio=hace_un_rato.time(),
                                                   inicio_real=timezone.now())
        self.p.refresh_from_db()

    def subir(self, momento='Llegada', archivo=None):
        return self.client.post(f'/pedidos/{self.p.pk}/fotos/subir/', {'momento': momento, 'foto': archivo or foto()})

    def test_el_chofer_las_sube_con_la_mudanza_en_curso(self):
        self.entrar(CHOFER)
        r = self.subir()
        self.assertEqual(r.status_code, 400)
        self.assertIn('mientras está en curso', r.json()['error'])
        self.en_curso()
        r = self.subir()
        self.assertTrue(r.json()['ok'])
        f = FotoPedido.objects.get()
        self.assertEqual((f.momento, f.usuario), ('Llegada', self.chofer))
        self.assertTrue(f.archivo.name.startswith(f'fotos_pedidos/{self.p.pk}/') and f.archivo.name.endswith('.jpg'))
        self.assertTrue(os.path.exists(f.archivo.path))
        self.entrar(AYUDANTE)  # el ayudante no: las sube el chofer, que es el responsable
        self.assertEqual(self.subir('Entrega').status_code, 400)
        self.assertEqual(FotoPedido.objects.count(), 1)
        self.entrar(ADMIN)  # el administrador sí
        self.assertTrue(self.subir('Entrega').json()['ok'])

    def test_solo_fotos_y_con_tope(self):
        self.en_curso()
        self.entrar(CHOFER)
        r = self.subir(archivo=foto(b'%PDF-1.4 un pdf', 'contrato.pdf'))
        self.assertIn('no es una foto', r.json()['error'])
        r = self.subir(momento='Antes')
        self.assertIn('Elegí si la foto es de cuando llegaron', r.json()['error'])
        for _ in range(fotos.MAX_POR_MOMENTO):
            self.assertTrue(self.subir().json()['ok'])
        self.assertIn('Ya hay 12 fotos', self.subir().json()['error'])

    def test_quien_las_ve(self):
        self.en_curso()
        f = fotos.subir(self.p, self.chofer, 'Llegada', foto())
        for dni, puede in ((CLIENTE, True), (ADMIN, True), (AYUDANTE, True)):
            self.entrar(dni)
            self.assertEqual(self.client.get(f'/fotos/{f.pk}/').status_code, 200 if puede else 404, dni)
        self.entrar(31555666)  # otro cliente
        self.assertEqual(self.client.get(f'/fotos/{f.pk}/').status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(f'/fotos/{f.pk}/').status_code, 404)

    def test_el_cliente_las_ve_en_su_pedido(self):
        self.en_curso()
        f = fotos.subir(self.p, self.chofer, 'Entrega', foto())
        self.entrar(CLIENTE)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertContains(r, 'Fotos de la mudanza')
        self.assertContains(r, f'src="/fotos/{f.pk}/"')
        self.assertNotContains(r, 'Agregar fotos')

    def test_las_fotos_van_en_el_relevamiento_y_en_terminamos(self):
        self.en_curso()
        self.entrar(CHOFER)
        r = self.client.get(f'/pedidos/{self.p.pk}/relevamiento/')
        self.assertContains(r, '1. Fotos al llegar')
        self.assertContains(r, 'data-momento="Llegada"')
        self.assertContains(r, '2. Lo que declaró el cliente')
        r = self.client.get(f'/pedidos/{self.p.pk}/terminar/')
        self.assertContains(r, '1. Fotos al entregar')
        self.assertContains(r, 'data-momento="Entrega"')
        self.assertContains(self.client.get(f'/pedidos/{self.p.pk}/fotos/'), 'Sacar o elegir fotos')

    def test_borrar_saca_tambien_el_archivo(self):
        self.en_curso()
        f = fotos.subir(self.p, self.chofer, 'Llegada', foto())
        ruta = f.archivo.path
        self.entrar(AYUDANTE)  # no la sacó él
        self.assertEqual(self.client.post(f'/fotos/{f.pk}/borrar/').status_code, 403)
        self.entrar(CHOFER)
        self.assertTrue(self.client.post(f'/fotos/{f.pk}/borrar/').json()['ok'])
        self.assertFalse(os.path.exists(ruta))
        # si se borra el pedido, tampoco quedan archivos sueltos
        f = fotos.subir(self.p, self.chofer, 'Llegada', foto())
        ruta = f.archivo.path
        Pedido.objects.get(pk=self.p.pk).delete()
        self.assertFalse(os.path.exists(ruta))
