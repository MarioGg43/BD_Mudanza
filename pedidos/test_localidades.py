"""La provincia y la localidad del pedido: el mini menú y el listado oficial de localidades (Georef)."""
from django.test import TestCase

from . import provincias, reglas
from .forms import PedidoForm


class ListadoOficialTest(TestCase):
    def test_reconoce_localidades_de_cada_provincia(self):
        self.assertTrue(provincias.es_localidad_oficial('Armstrong', 'Santa Fe'))
        self.assertTrue(provincias.es_localidad_oficial('villa carlos paz', 'Córdoba'))   # sin tildes ni mayúsculas
        self.assertTrue(provincias.es_localidad_oficial('Palermo', 'Ciudad de Buenos Aires'))
        self.assertTrue(provincias.es_localidad_oficial('Cerrillos', 'Salta'))
        self.assertFalse(provincias.es_localidad_oficial('Cerrillos', 'Tierra del Fuego'))
        self.assertFalse(provincias.es_localidad_oficial('Jajaja', 'Salta'))
        self.assertFalse(provincias.es_localidad_oficial('', 'Salta'))

    def test_una_localidad_real_que_parece_al_azar_no_frena_la_direccion(self):
        # «Armstrong» tiene 5 consonantes seguidas y «Riacho He-He» parece una risa, pero existen
        for destino in ('San Martín 100, Armstrong, Santa Fe', 'Ruta 86 km 3, Riacho He-He, Formosa'):
            errores = {}
            reglas._validar_direcciones('Belgrano 100, Salta', destino, errores)
            self.assertNotIn('destino', errores, destino)
        # lo que escribe la persona se sigue revisando
        errores = {}
        reglas._validar_direcciones('Belgrano 100, Salta', 'Jajaja 100, Armstrong, Santa Fe', errores)
        self.assertIn('destino', errores)
        errores = {}
        reglas._validar_direcciones('Belgrano 100, Salta', 'San Martín 100, Xkcdtrp, Santa Fe', errores)
        self.assertIn('destino', errores)

    def test_el_formulario_acepta_localidades_reales_cortas_o_raras(self):
        f = PedidoForm({'provincia_origen': 'Santiago del Estero', 'localidad_origen': 'El 49', 'calle_origen': 'Mitre 10',
                        'provincia_destino': 'Santa Fe', 'localidad_destino': 'Armstrong', 'calle_destino': 'Belgrano 100'})
        f.is_valid()
        self.assertNotIn('localidad_origen', f.errors)
        self.assertNotIn('localidad_destino', f.errors)
        self.assertEqual(f.cleaned_data['localidad_destino'], 'Armstrong')
        f = PedidoForm({'provincia_origen': 'Salta', 'localidad_origen': 'jajaja'})
        f.is_valid()
        self.assertIn('localidad_origen', f.errors)

    def test_los_campos_llevan_el_mini_menu(self):
        html = str(PedidoForm()['provincia_destino']) + str(PedidoForm()['localidad_destino'])
        self.assertIn('data-mini-menu', html)
        self.assertIn('data-buscar="Buscar provincia…"', html)
        self.assertIn('data-sugerencias', html)
        self.assertIn('data-provincia="provincia_destino"', html)
        self.assertIn('datos/localidades_ar.json', html)
        self.assertNotIn('list="localidadesSalta"', html)
