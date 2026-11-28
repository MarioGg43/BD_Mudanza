"""Pruebas del mapa del recorrido. OpenRouteService se simula: no hace falta internet ni clave."""
from datetime import time, timedelta
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from pedidos import mapa, reglas
from pedidos.test_vistas import ADMIN, CHOFER, BaseVistas
from usuarios.models import Objeto

AYUDANTE = 38999888

GEOCODIFICADO = {
    'Origen 1': {'features': [{'geometry': {'coordinates': [-65.41, -24.78]}, 'properties': {'label': 'Origen 1, Salta'}}]},
    'Destino 2': {'features': [{'geometry': {'coordinates': [-65.39, -24.80]}, 'properties': {'label': 'Destino 2, Salta'}}]},
}
RUTA = {'features': [{'geometry': {'type': 'LineString', 'coordinates': [[-65.41, -24.78], [-65.39, -24.80]]},
                      'properties': {'summary': {'distance': 12345.6, 'duration': 1530}}}]}


def ors_simulado(url, cuerpo=None):
    """Responde como OpenRouteService: geocodificación por el texto buscado, o la ruta."""
    if '/pelias/' in url:
        for direccion, respuesta in GEOCODIFICADO.items():
            if direccion.replace(' ', '+') in url:
                return respuesta
        return {'features': []}
    return RUTA


@override_settings(ORS_API_KEY='clave-de-prueba')
class RecorridoTest(BaseVistas):
    def setUp(self):
        cache.clear()
        self.pedido = self.con_chofer(self.pedido_de(self.cliente))
        self.url = f'/pedidos/{self.pedido.pk}/recorrido/'

    def test_el_cliente_ve_el_recorrido_con_km_y_tiempo(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', side_effect=ors_simulado):
            datos = self.client.get(self.url).json()
        self.assertTrue(datos['ok'])
        self.assertEqual(datos['km'], 12.3)
        self.assertEqual(datos['minutos'], 26)
        self.assertEqual(datos['origen']['etiqueta'], 'Origen 1, Salta')
        self.assertEqual(datos['ruta']['type'], 'LineString')  # GeoJSON, lo dibuja Leaflet
        self.assertIn('google.com/maps/dir/', datos['como_llegar'])

    def test_el_mismo_recorrido_no_se_vuelve_a_consultar(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', side_effect=ors_simulado) as ors:
            self.client.get(self.url)
            self.client.get(self.url)
        self.assertEqual(ors.call_count, 3)  # 2 direcciones + 1 ruta, una sola vez

    def test_quien_puede_verlo(self):
        with mock.patch.object(mapa, '_pedir', side_effect=ors_simulado):
            for dni, estado in ((self.cliente.DNI, 200), (ADMIN, 200), (CHOFER, 200),
                                (self.otro.DNI, 404), (AYUDANTE, 404)):  # otro cliente / no asignado
                self.entrar(dni)
                self.assertEqual(self.client.get(self.url).status_code, estado, msg=str(dni))
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_direccion_que_no_existe(self):
        self.pedido.origen = 'Calle Inventada 999'
        self.pedido.save()
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', side_effect=ors_simulado):
            datos = self.client.get(self.url).json()
        self.assertFalse(datos['ok'])
        self.assertIn('No encontramos «Calle Inventada 999»', datos['error'])
        self.assertIn('google.com/maps/dir/', datos['como_llegar'])  # el botón sigue andando

    def test_direcciones_vagas_en_el_mismo_punto(self):
        # «zona norte» y «zona este» las ubica en el mismo lugar: no se muestra un recorrido de 0 km
        self.pedido.destino = 'Origen 1'
        self.pedido.save()
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', side_effect=ors_simulado) as ors:
            datos = self.client.get(self.url).json()
        self.assertFalse(datos['ok'])
        self.assertIn('caen en el mismo punto', datos['error'])
        self.assertEqual(ors.call_count, 2)  # ni se pide la ruta

    def test_servicio_caido(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', side_effect=mapa.ErrorMapa('No hay conexión con el servicio de mapas.')):
            datos = self.client.get(self.url).json()
        self.assertFalse(datos['ok'])
        self.assertEqual(datos['error'], 'No hay conexión con el servicio de mapas.')

    @override_settings(ORS_API_KEY='')
    def test_sin_clave_avisa_y_no_consulta(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir') as ors:
            datos = self.client.get(self.url).json()
        ors.assert_not_called()
        self.assertFalse(datos['ok'])
        self.assertIn('falta la clave', datos['error'])

    def test_el_detalle_trae_el_mapa_y_el_portal_el_boton(self):
        self.entrar(self.cliente.DNI)
        r = self.client.get(f'/pedidos/{self.pedido.pk}/')
        self.assertContains(r, f'data-mapa-recorrido="{self.url}"')
        self.assertContains(r, 'Cómo llegar')
        self.entrar(CHOFER)
        self.assertContains(self.client.get('/portal/'),
                            'https://www.google.com/maps/dir/?api=1&amp;origin=Origen+1&amp;destination=Destino+2')


class ComoLlegarTest(BaseVistas):
    def test_el_enlace_lleva_las_dos_direcciones(self):
        self.assertEqual(mapa.como_llegar('Zuviría 150, Salta', 'Av. Belgrano 1250'),
                         'https://www.google.com/maps/dir/?api=1&origin=Zuvir%C3%ADa+150%2C+Salta'
                         '&destination=Av.+Belgrano+1250&travelmode=driving')


INVERSA = {'features': [{'properties': {'street': 'Avenida Belgrano', 'housenumber': '1250', 'locality': 'Salta',
                                        'region': 'Salta', 'label': 'Avenida Belgrano 1250, Salta, SA, Argentina'}}]}


@override_settings(ORS_API_KEY='clave-de-prueba')
class ElegirEnElMapaTest(BaseVistas):
    URL = '/pedidos/direccion/?lat=-24.7869&lon=-65.4155'

    def setUp(self):
        cache.clear()

    def test_el_cliente_toca_el_mapa_y_recibe_la_direccion(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', return_value=INVERSA) as ors:
            datos = self.client.get(self.URL).json()
            self.client.get(self.URL)  # el mismo punto otra vez: sale de la caché
        # entera y en partes, para completar la calle, la localidad y la provincia
        self.assertEqual(datos, {'ok': True, 'direccion': 'Avenida Belgrano 1250, Salta', 'calle': 'Avenida Belgrano 1250',
                                 'localidad': 'Salta', 'provincia': 'Salta'})
        self.assertEqual(ors.call_count, 1)
        self.assertIn('api.heigit.org/pelias/v1/reverse?', ors.call_args.args[0])

    def test_la_capital_se_llama_como_la_provincia(self):
        self.entrar(self.cliente.DNI)
        capital = {'features': [{'properties': {'street': 'Avenida Manuel Belgrano', 'housenumber': '901',
                                                'county': 'Capital (Salta)', 'region': 'Salta'}}]}
        with mock.patch.object(mapa, '_pedir', return_value=capital):
            datos = self.client.get(self.URL).json()
        self.assertEqual((datos['localidad'], datos['provincia'], datos['direccion']),
                         ('Salta', 'Salta', 'Avenida Manuel Belgrano 901, Salta'))

    def test_sin_calle_usa_la_etiqueta(self):
        self.entrar(self.cliente.DNI)
        sin_calle = {'features': [{'properties': {'label': 'Parque San Martín, Salta, Argentina'}}]}
        with mock.patch.object(mapa, '_pedir', return_value=sin_calle):
            self.assertEqual(self.client.get(self.URL).json()['direccion'], 'Parque San Martín, Salta')

    def test_punto_sin_direccion(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', return_value={'features': []}):
            datos = self.client.get(self.URL).json()
        self.assertFalse(datos['ok'])
        self.assertIn('No encontramos una dirección en ese punto', datos['error'])

    def test_coordenadas_malas_o_fuera_del_pais(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir') as ors:
            self.assertEqual(self.client.get('/pedidos/direccion/?lat=hola&lon=1').status_code, 400)
            self.assertEqual(self.client.get('/pedidos/direccion/?lat=40.4&lon=-3.7').status_code, 400)  # Madrid
        ors.assert_not_called()

    def test_solo_quien_registra_pedidos(self):
        with mock.patch.object(mapa, '_pedir', return_value=INVERSA):
            self.assertEqual(self.client.get(self.URL).status_code, 401)   # sin sesión
            self.entrar(ADMIN)                                             # no registra pedidos
            self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_el_formulario_trae_el_boton_del_mapa(self):
        self.entrar(self.cliente.DNI)
        r = self.client.get('/pedidos/nuevo/')
        self.assertContains(r, 'data-elegir-en-mapa="id_calle_origen"')
        self.assertContains(r, 'data-elegir-en-mapa="id_calle_destino"')
        self.assertContains(r, 'id="modalMapa"')

    @override_settings(ORS_API_KEY='')
    def test_sin_clave_no_hay_boton(self):
        self.entrar(self.cliente.DNI)
        r = self.client.get('/pedidos/nuevo/')
        self.assertNotContains(r, 'data-elegir-en-mapa')
        self.assertNotContains(r, 'id="modalMapa"')


def _lugar(lon, lat, label, region_a, **props):
    return {'features': [{'geometry': {'coordinates': [lon, lat]},
                          'properties': {'label': label, 'region_a': region_a, **props}}]}


class BuscarEnSaltaTest(BaseVistas):
    """La dirección se busca primero en la provincia de Salta. Antes «Av. Belgrano 100, Salta» caía en
    Santiago del Estero porque el servicio prefería la calle con el número exacto de otra provincia."""

    def responder(self, en_salta, en_pais):
        def ors(url, cuerpo=None):
            return (en_salta if 'boundary.rect' in url else en_pais) or {'features': []}
        return mock.patch.object(mapa, '_pedir', side_effect=ors)

    def test_se_queda_en_salta_aunque_afuera_haya_una_coincidencia_exacta(self):
        salta = _lugar(-65.41, -24.78, 'Balcarce, SA, Argentina', 'SA')
        tucuman = _lugar(-65.19, -26.82, '500 Balcarce, San Miguel de Tucumán, TM', 'TM',
                         locality='San Miguel de Tucumán', region='Tucumán')
        with self.responder(salta, tucuman):
            self.assertEqual(mapa.geocodificar('Balcarce 500')[2], 'Balcarce, SA, Argentina')

    def test_si_escribio_otra_ciudad_va_afuera(self):
        salta = _lugar(-65.41, -24.78, 'Bartolomé Mitre, SA, Argentina', 'SA')
        cordoba = _lugar(-64.19, -31.41, '50 Mitre, Córdoba, Argentina', 'CD', locality='Córdoba', region='Córdoba')
        with self.responder(salta, cordoba):
            self.assertEqual(mapa.geocodificar('Mitre 50, cordoba')[2], '50 Mitre, Córdoba, Argentina')

    def test_un_nombre_de_calle_no_cuenta_como_otra_ciudad(self):
        salta = _lugar(-65.41, -24.78, '20 de Febrero, SA, Argentina', 'SA')
        misiones = _lugar(-54.75, -27.37, 'Entre Ríos y 25 de Mayo, MN', 'MN', locality='25 de Mayo', region='Misiones')
        with self.responder(salta, misiones):
            self.assertEqual(mapa.geocodificar('entre 20 de febrero y 25 de mayo')[2], '20 de Febrero, SA, Argentina')

    def test_fuera_de_salta_solo_si_se_escribio_la_ciudad(self):
        jujuy = _lugar(-65.30, -24.18, 'Belgrano 10, San Salvador de Jujuy', 'JY',
                       locality='San Salvador de Jujuy', region='Jujuy')
        with self.responder(None, jujuy):
            self.assertEqual(mapa.geocodificar('Belgrano 10, Jujuy')[2], 'Belgrano 10, San Salvador de Jujuy')
            # sin la ciudad, no se toma lo primero que haya en el país (antes iba a parar a Misiones)
            with self.assertRaises(mapa.ErrorMapa) as ctx:
                mapa.geocodificar('Belgrano 10')
            self.assertIn('agregá la ciudad', str(ctx.exception))
        with self.responder(None, None), self.assertRaises(mapa.ErrorMapa):
            mapa.geocodificar('Calle Inventada 999')

    def test_con_la_localidad_busca_la_calle_cerca_de_ella(self):
        llamados = []

        def ors(url, cuerpo=None):
            llamados.append(url)
            if '/search/structured?' in url:   # dónde queda Cerrillos
                return {'features': [{'geometry': {'coordinates': [-65.48, -24.90]},
                                      'properties': {'layer': 'locality', 'region': 'Salta'}}]}
            return {'features': [{'geometry': {'coordinates': [-65.481, -24.901]},
                                  'properties': {'label': 'Belgrano 120, Cerrillos, SA, Argentina'}}]}
        with mock.patch.object(mapa, '_pedir', side_effect=ors):
            self.assertEqual(mapa.geocodificar('Belgrano 120, Cerrillos, Salta'),
                             (-65.481, -24.901, 'Belgrano 120, Cerrillos, SA, Argentina'))
        self.assertIn('locality=Cerrillos', llamados[0])
        self.assertIn('text=Belgrano+120%2C+Cerrillos', llamados[1])
        self.assertIn('boundary.circle.radius=12', llamados[1])                  # a menos de 12 km

    def test_si_no_conoce_la_localidad_busca_como_antes(self):
        provincia_entera = {'features': [{'geometry': {'coordinates': [-64.8, -24.3]},
                                          'properties': {'layer': 'region', 'region': 'Salta'}}]}
        salta = _lugar(-65.41, -24.78, 'Balcarce, SA, Argentina', 'SA')

        def ors(url, cuerpo=None):
            return provincia_entera if '/search/structured?' in url else salta
        with mock.patch.object(mapa, '_pedir', side_effect=ors):
            self.assertEqual(mapa.geocodificar('Balcarce 500, Pueblo Inventado, Salta')[2], 'Balcarce, SA, Argentina')

    def test_cuota_agotada_no_dice_que_la_clave_es_mala(self):
        from io import BytesIO
        from urllib.error import HTTPError
        error = HTTPError(mapa.URL_ORS, 403, 'Forbidden', {}, BytesIO(b'{"error": "Quota exceeded"}'))
        with mock.patch.object(mapa, 'urlopen', side_effect=error), self.assertRaises(mapa.ErrorMapa) as ctx:
            mapa._pedir(mapa.URL_BUSCAR + '/search?text=x')
        self.assertIn('límite de consultas', str(ctx.exception))


@override_settings(ORS_API_KEY='clave-de-prueba')
class PuntoExactoTest(BaseVistas):
    """El punto que el cliente marcó en el mapa se guarda en el pedido y el mapa lo usa directo."""

    def setUp(self):
        cache.clear()

    def registrar(self, puntos, origen='Origen 1', destino='Destino 2'):
        return reglas.registrar_pedido(
            self.cliente, timezone.localdate() + timedelta(days=4), time(9, 0), origen, destino,
            self.local.id_servicio, 'AD-321-JK',
            [{'objeto': Objeto.objects.get(nom_objeto='Cajas'), 'cantidad': 2, 'fragil': False}], puntos=puntos)

    def test_se_guarda_el_punto_y_se_descarta_uno_fuera_de_la_argentina(self):
        p = self.registrar({'origen': (-24.789123, -65.410456), 'destino': (40.4, -3.7)})  # destino: Madrid
        self.assertEqual((float(p.lat_origen), float(p.lon_origen)), (-24.789123, -65.410456))
        self.assertIsNone(p.lat_destino)

    def test_el_recorrido_usa_el_punto_y_no_busca_esa_direccion(self):
        p = self.con_chofer(self.registrar({'origen': (-24.79, -65.41), 'destino': None}))
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', side_effect=ors_simulado) as ors:
            datos = self.client.get(f'/pedidos/{p.pk}/recorrido/').json()
        self.assertTrue(datos['ok'])
        self.assertEqual((datos['origen']['lat'], datos['origen']['lon']), (-24.79, -65.41))
        self.assertEqual(ors.call_count, 2)  # solo el destino (sin punto) y la ruta
        self.assertIn('origin=-24.790000%2C-65.410000', datos['como_llegar'])  # Google va al punto exacto
        self.assertIn('destination=Destino+2', datos['como_llegar'])

    def test_si_cambia_la_direccion_el_punto_viejo_se_descarta(self):
        p = self.registrar({'origen': (-24.79, -65.41), 'destino': (-24.80, -65.39)})
        datos = dict(fecha_servicio=timezone.localdate() + timedelta(days=4), hora_servicio=time(9, 0),
                     id_servicio=self.local.id_servicio, patente='AD-321-JK',
                     items=[{'objeto': Objeto.objects.get(nom_objeto='Cajas'), 'cantidad': 2, 'fragil': False}])
        reglas.modificar_pedido(p.pk, self.cliente, origen='Otra calle 5', destino='Destino 2',
                                puntos={'origen': (-24.79, -65.41), 'destino': (-24.80, -65.39)}, **datos)
        p.refresh_from_db()
        self.assertIsNone(p.lat_origen)               # cambió el texto con el mismo punto: no corresponde
        self.assertEqual(float(p.lat_destino), -24.8)  # el destino no cambió: queda

    def test_es_aca_devuelve_donde_cae_la_direccion(self):
        self.entrar(self.cliente.DNI)
        with mock.patch.object(mapa, '_pedir', side_effect=ors_simulado):
            datos = self.client.get('/pedidos/ubicar/', {'direccion': 'Origen 1'}).json()
        self.assertEqual(datos, {'ok': True, 'lat': -24.78, 'lon': -65.41, 'etiqueta': 'Origen 1, Salta'})
        self.assertEqual(self.client.get('/pedidos/ubicar/', {'direccion': 'ab'}).status_code, 400)

    def test_el_formulario_manda_el_punto(self):
        from pedidos.forms import PedidoForm
        form = PedidoForm({'lat_origen': '-24.79', 'lon_origen': '-65.41', 'lat_destino': '', 'lon_destino': ''})
        form.is_valid()
        self.assertEqual(form.puntos(), {'origen': (-24.79, -65.41), 'destino': None})
