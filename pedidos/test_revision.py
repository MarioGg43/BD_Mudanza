"""Cosas que el sistema aceptaba y no tenían sentido (revisión antes del recuperatorio)."""
from datetime import time, timedelta

from django.utils import timezone

from pedidos import reglas
from pedidos.forms import MaterialForm, ObjetoForm, ServicioForm
from pedidos.test_vistas import ADMIN, CHOFER, BaseVistas
from usuarios import operaciones
from usuarios.models import Objeto, Rol, Usuario, Vehiculo
from usuarios.reglas_roles import ErrorRol, guardar_rol
from vehiculos.forms import VehiculoForm


class RevisionTest(BaseVistas):
    def setUp(self):
        self.admin = Usuario.objects.get(DNI=ADMIN)
        self.chofer = Usuario.objects.get(DNI=CHOFER)

    def con_mudanza(self):
        p = self.pedido_de(self.cliente, dias=3)
        reglas.asignar_personal(p.pk, self.chofer.pk)
        return p

    def test_no_se_da_de_baja_a_quien_tiene_mudanzas_asignadas(self):
        p = self.con_mudanza()
        with self.assertRaises(operaciones.ErrorUsuario) as ctx:
            operaciones.dar_de_baja(self.admin, self.chofer)
        self.assertIn(f'Tiene mudanzas asignadas: N° {p.pk}', str(ctx.exception))
        self.assertTrue(Usuario.objects.get(DNI=CHOFER).Activo)

    def test_no_se_cambia_el_rol_de_quien_tiene_mudanzas_asignadas(self):
        self.con_mudanza()
        ayudante = Rol.objects.get(nom_rol='Ayudante de Carga')
        with self.assertRaises(operaciones.ErrorUsuario) as ctx:
            operaciones.cambiar_rol(self.admin, self.chofer, ayudante.id_rol)
        self.assertIn('después podés cambiarle el rol', str(ctx.exception))

    def test_un_objeto_nuevo_no_puede_ser_otro_mal_escrito(self):
        for nombre, parecido in [('Eladera', 'Heladera'), ('Telebisor', 'Televisor'), ('Lavaropas', 'Lavarropas')]:
            f = ObjetoForm({'nom_objeto': nombre, 'Activo': True})
            self.assertFalse(f.is_valid(), nombre)
            self.assertIn(f'Se parece a «{parecido}»', f.errors['nom_objeto'][0])
        # otra cosa de verdad, aunque se escriba parecido, sí (cambian los números)
        self.assertTrue(ObjetoForm({'nom_objeto': 'Cama 3 plazas', 'Activo': True}).is_valid())
        self.assertTrue(ObjetoForm({'nom_objeto': 'Piano', 'Activo': True}).is_valid())
        # editar uno sin cambiarle el nombre no choca consigo mismo
        heladera = Objeto.objects.get(nom_objeto='Heladera')
        self.assertTrue(ObjetoForm({'nom_objeto': 'Heladera', 'Activo': True}, instance=heladera).is_valid())

    def test_un_servicio_no_repite_el_nombre_de_otro(self):
        base = {'Categoria': 'Principal', 'Precio_base': 90000, 'Duracion_horas': 5, 'Activo': True}
        for nombre in ('Mudanza local', 'mudanza LOCAL', 'Mudanzas locales'):
            f = ServicioForm({**base, 'Tipo_servicio': nombre})
            self.assertFalse(f.is_valid(), nombre)
            self.assertEqual(f.errors['Tipo_servicio'], ['Ya existe el servicio «Mudanza local».'])
        self.assertTrue(ServicioForm({**base, 'Tipo_servicio': 'Flete express'}).is_valid())

    def test_precios_razonables(self):
        base = {'Tipo_servicio': 'Flete express', 'Categoria': 'Principal', 'Duracion_horas': 5, 'Activo': True}
        for precio in (1, 999, 100000001):
            self.assertIn('Precio_base', ServicioForm({**base, 'Precio_base': precio}).errors, precio)
        self.assertTrue(ServicioForm({**base, 'Precio_base': 1000}).is_valid())

    def test_stock_minimo_con_tope(self):
        datos = {'nom_material': 'Precintos', 'unidad_material': 'unidades', 'Activo': True}
        self.assertIn('stock_min_material', MaterialForm({**datos, 'stock_min_material': 99999999}).errors)
        self.assertTrue(MaterialForm({**datos, 'stock_min_material': 50}).is_valid())

    def vehiculo(self, **cambios):
        datos = {'patente': 'AF123GH', 'marca_modelo': 'Iveco Daily', 'tipo_vehiculo': 'Camión Chico',
                 'capacidad_kg': 1500, 'capacidad_m3': 12, 'estado': 'Disponible', 'kilometraje': 1000, 'anio': 2020}
        datos.update(cambios)
        return VehiculoForm(datos)

    def test_el_tipo_de_camion_va_con_lo_que_carga(self):
        self.assertTrue(self.vehiculo().is_valid())
        f = self.vehiculo(capacidad_kg=30000, capacidad_m3=90)
        self.assertEqual(f.errors['capacidad_kg'], ['Un «Camión Chico» carga de 100 a 2.000 kg. Revisá la carga o elegí '
                                                    'otro tipo de vehículo.'])
        self.assertIn('capacidad_m3', f.errors)
        self.assertIn('capacidad_kg', self.vehiculo(tipo_vehiculo='Camión Grande', capacidad_kg=200, capacidad_m3=1).errors)
        # la flota de la empresa entra en sus tipos
        for v in Vehiculo.objects.all():
            (kg_min, kg_max), (m3_min, m3_max) = VehiculoForm.TAMANOS[v.tipo_vehiculo]
            self.assertTrue(kg_min <= v.capacidad_kg <= kg_max and m3_min <= v.capacidad_m3 <= m3_max, v)

    def test_el_kilometraje_no_baja(self):
        v = Vehiculo.objects.get(pk='AD-321-JK')
        datos = {'patente': v.patente, 'marca_modelo': v.marca_modelo, 'tipo_vehiculo': v.tipo_vehiculo,
                 'capacidad_kg': v.capacidad_kg, 'capacidad_m3': v.capacidad_m3, 'estado': v.estado, 'anio': v.anio}
        f = VehiculoForm({**datos, 'kilometraje': v.kilometraje - 1}, instance=v)
        self.assertIn('El kilometraje no puede bajar', f.errors['kilometraje'][0])
        v = Vehiculo.objects.get(pk='AD-321-JK')
        self.assertTrue(VehiculoForm({**datos, 'kilometraje': v.kilometraje + 500}, instance=v).is_valid())

    def test_un_rol_necesita_al_menos_un_permiso(self):
        with self.assertRaises(ErrorRol) as ctx:
            guardar_rol(None, 'Supervisor', '', [], self.admin)
        self.assertIn('Elegí al menos un permiso', ctx.exception.errores['permisos'])

    def test_las_pantallas_del_personal_tienen_icono(self):
        self.entrar(ADMIN)
        self.assertContains(self.client.get('/tablero/'), 'rel="icon"')


class TextosYPesosTest(BaseVistas):
    """Los textos sin sentido o groseros se frenan en todas las pantallas; los pesos se escriben con puntos."""

    def test_el_registro_frena_nombres_en_broma_y_dni_de_corrido(self):
        r = self.client.post('/registro/', {'dni': '12345678', 'apellido': 'Jajaja', 'nombre': 'Puto',
                                             'correo': 'nuevo@ejemplo.com', 'telefono': '387 4112233',
                                             'clave': 'Clave.123', 'clave2': 'Clave.123'})
        self.assertContains(r, 'Revisá el DNI: no parece un DNI real.')
        self.assertContains(r, 'Revisá el apellido: no parece escrito en serio.')
        self.assertContains(r, 'Revisá el nombre: tiene palabras que no corresponden.')

    def test_otro_y_su_detalle_tampoco(self):
        from usuarios.models import Objeto
        otro = Objeto.objects.get(nom_objeto='Otro')
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.registrar_pedido(self.cliente, timezone.localdate() + timedelta(days=3), time(9, 0),
                                    'Av. Belgrano 100, Salta', 'Mitre 50, Cerrillos, Salta', self.local.pk, 'AD-321-JK',
                                    [{'objeto': otro, 'cantidad': 1, 'observacion': 'jajaja'}])
        self.assertIn('no parece escrito en serio', ctx.exception.errores['inventario'])
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.registrar_pedido(self.cliente, timezone.localdate() + timedelta(days=3), time(9, 0),
                                    'Av. Belgrano 100, Salta', 'Mitre 50, Cerrillos, Salta', self.local.pk, 'AD-321-JK',
                                    [{'objeto': Objeto.objects.get(nom_objeto='Cajas'), 'cantidad': 1, 'observacion': 'una mierda'}])
        self.assertIn('tiene palabras que no corresponden', ctx.exception.errores['inventario'])

    def test_el_motivo_de_anular(self):
        p = self.pedido_de(self.cliente, dias=3)
        with self.assertRaises(reglas.ErrorPedido) as ctx:
            reglas.anular(p.pk, Usuario.objects.get(DNI=ADMIN), 'jajajaja no va')
        self.assertEqual(ctx.exception.errores['motivo'], 'Revisá el motivo: no parece escrito en serio.')

    def test_el_precio_base_con_puntos(self):
        f = ServicioForm({'Tipo_servicio': 'Flete express', 'Categoria': 'Principal', 'Precio_base': '$ 95.000',
                          'Duracion_horas': 5, 'Activo': True})
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data['Precio_base'], 95000)
        html = str(ServicioForm(instance=self.local)['Precio_base'])
        self.assertIn('value="185.000"', html)
        self.assertIn('data-pesos', html)
        self.entrar(ADMIN)
        self.assertContains(self.client.get(f'/servicios/{self.local.pk}/editar/'), '<span class="input-group-text">$</span>', html=True)
