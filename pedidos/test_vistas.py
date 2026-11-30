"""Pruebas de las pantallas del pedido: permisos, consulta y detalle."""
import io
from datetime import datetime, time, timedelta
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from pedidos import reglas
from pedidos.permisos import tiene_permiso
from usuarios.models import Objeto, Pedido, Rol, Servicio, Usuario
from usuarios.utils import hash_password

ADMIN, CHOFER, CLIENTE = 35123456, 40987654, 29876543


def id_obj(nombre):
    return str(Objeto.objects.get(nom_objeto=nombre).pk)


class BaseVistas(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('init_data', stdout=io.StringIO())
        cls.cliente = Usuario.objects.get(DNI=CLIENTE)
        cls.otro = Usuario.objects.create(
            DNI=31555666, Nombre='Jorge', Apellido='Herrera', Correo='jorge.herrera@ejemplo.com',
            NombreUsuario='herreraj', Clave=hash_password('Cliente123!'), DebeCambiarClave=False,
            idRol=Rol.objects.get(nom_rol='Cliente'))
        cls.local = Servicio.objects.get(Tipo_servicio='Mudanza local')

    def entrar(self, dni):
        s = self.client.session
        s['usuario_dni'] = dni
        s['usuario_rol'] = Usuario.objects.get(DNI=dni).idRol.nom_rol
        s.save()

    def con_chofer(self, pedido):
        reglas.asignar_personal(pedido.pk, Usuario.objects.get(DNI=CHOFER).pk)
        return pedido

    def pedido_de(self, cliente, dias=1, patente='AD-321-JK'):
        return reglas.registrar_pedido(
            cliente, timezone.localdate() + timedelta(days=dias), time(9, 0), 'Origen 1', 'Destino 2',
            self.local.id_servicio, patente,
            [{'objeto': Objeto.objects.get(nom_objeto='Cajas'), 'cantidad': 2, 'fragil': False}])


class PermisosTest(BaseVistas):
    def test_tiene_permiso_segun_la_tabla(self):
        admin, chofer = Usuario.objects.get(DNI=ADMIN), Usuario.objects.get(DNI=CHOFER)
        self.assertTrue(tiene_permiso(self.cliente, 'PED_REGISTRAR'))
        self.assertFalse(tiene_permiso(self.cliente, 'PED_ANULAR'))
        self.assertTrue(tiene_permiso(admin, 'PED_ANULAR'))
        self.assertFalse(tiene_permiso(admin, 'PED_REGISTRAR'))
        self.assertFalse(tiene_permiso(chofer, 'PED_CONSULTAR'))

    def test_sin_sesion_va_al_login(self):
        self.assertRedirects(self.client.get('/pedidos/'), '/login/')

    def test_chofer_no_entra(self):
        self.entrar(CHOFER)
        self.assertEqual(self.client.get('/pedidos/').status_code, 403)

    def test_login_del_cliente_va_a_sus_pedidos(self):
        r = self.client.post('/login/', {'usuario': 'gomezm', 'clave': 'Cliente123!'})
        self.assertRedirects(r, '/pedidos/')

    def test_el_portal_manda_al_cliente_a_sus_pedidos(self):
        self.entrar(CLIENTE)
        self.assertRedirects(self.client.get('/portal/'), '/pedidos/')


class ConsultaTest(BaseVistas):
    def setUp(self):
        self.mio = self.pedido_de(self.cliente)
        self.ajeno = self.pedido_de(self.otro, dias=2)

    def test_el_cliente_ve_solo_los_suyos(self):
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/')
        ids = [p.pk for p in r.context['pedidos']]
        self.assertIn(self.mio.pk, ids)
        self.assertNotIn(self.ajeno.pk, ids)
        self.assertNotIn('cliente', r.context['form'].fields)

    def test_el_admin_ve_todos_y_filtra_por_cliente(self):
        self.entrar(ADMIN)
        r = self.client.get('/pedidos/')
        self.assertEqual(len(r.context['pedidos']), 3)
        r = self.client.get('/pedidos/', {'cliente': self.otro.id_usuario})
        self.assertEqual([p.pk for p in r.context['pedidos']], [self.ajeno.pk])

    def test_filtros_por_fecha_estado_y_servicio(self):
        self.entrar(ADMIN)
        hoy = timezone.localdate()
        r = self.client.get('/pedidos/', {'desde': (hoy + timedelta(days=2)).isoformat(),
                                          'estado': 'Pendiente', 'servicio': self.local.id_servicio})
        self.assertEqual([p.pk for p in r.context['pedidos']], [self.ajeno.pk])

    def test_detalle_propio(self):
        self.entrar(CLIENTE)
        r = self.client.get(f'/pedidos/{self.mio.pk}/')
        self.assertContains(r, 'Origen 1')
        self.assertContains(r, 'Pendiente')

    def test_detalle_ajeno_da_404(self):
        self.entrar(CLIENTE)
        self.assertEqual(self.client.get(f'/pedidos/{self.ajeno.pk}/').status_code, 404)

    def test_el_admin_ve_cualquier_detalle(self):
        self.entrar(ADMIN)
        self.assertEqual(self.client.get(f'/pedidos/{self.ajeno.pk}/').status_code, 200)


class RegistrarPantallaTest(BaseVistas):
    def datos(self, **cambios):
        manana = (timezone.localdate() + timedelta(days=1)).isoformat()
        d = {'fecha_servicio': manana, 'hora_servicio': '10:15', 'calle_origen': 'Av. Belgrano 100', 'localidad_origen': 'Salta', 'provincia_origen': 'Salta',
             'calle_destino': 'Mitre 50', 'localidad_destino': 'Salta', 'provincia_destino': 'Salta', 'servicio': self.local.id_servicio, 'vehiculo': 'AD-321-JK',
             'inv-TOTAL_FORMS': '2', 'inv-INITIAL_FORMS': '0', 'inv-MIN_NUM_FORMS': '1', 'inv-MAX_NUM_FORMS': '50',
             'inv-0-objeto': id_obj('Heladera'), 'inv-0-cantidad': '1', 'inv-0-fragil': 'on',
             'inv-1-objeto': id_obj('Cajas'), 'inv-1-cantidad': '10'}
        d.update(cambios)
        return d

    def test_el_cliente_registra_y_va_al_detalle(self):
        self.entrar(CLIENTE)
        r = self.client.post('/pedidos/nuevo/', self.datos())
        p = Pedido.objects.latest('id_pedido')
        self.assertRedirects(r, f'/pedidos/{p.pk}/', fetch_redirect_response=False)
        self.assertEqual((p.idUsuario, p.estado, p.total), (self.cliente, 'Pendiente', 185000))
        self.assertEqual(p.hora_servicio, time(10, 15))
        self.assertEqual(p.detalles.get().idServicio, self.local)
        self.assertEqual(p.inventario.count(), 2)
        detalle = self.client.get(r.url)
        self.assertContains(detalle, f'Pedido N° {p.pk} registrado')
        self.assertContains(detalle, 'de 10:15 a 20:15 (aprox.)')
        self.assertContains(self.client.get('/pedidos/'), '10:15')

    def test_las_direcciones_se_guardan_con_localidad_y_provincia(self):
        self.entrar(CLIENTE)
        en_3_dias = (timezone.localdate() + timedelta(days=3)).isoformat()   # se puede modificar hasta 24 h antes
        self.client.post('/pedidos/nuevo/', self.datos(fecha_servicio=en_3_dias, localidad_origen='el carril',
                                                       localidad_destino='Cerrillos'))
        p = Pedido.objects.latest('id_pedido')
        self.assertEqual((p.origen, p.destino), ('Av. Belgrano 100, El Carril, Salta', 'Mitre 50, Cerrillos, Salta'))
        # al modificarlo, cada parte vuelve a su lugar
        r = self.client.get(f'/pedidos/{p.pk}/modificar/')
        self.assertEqual(r.context['form'].initial['localidad_origen'], 'El Carril')
        self.assertEqual(r.context['form'].initial['calle_destino'], 'Mitre 50')

    def test_el_servicio_tiene_que_corresponder_a_las_provincias(self):
        self.entrar(CLIENTE)
        antes = Pedido.objects.count()
        # «Mudanza local» con el destino en Córdoba: se avisa y no se guarda
        r = self.client.post('/pedidos/nuevo/', self.datos(localidad_destino='Córdoba', provincia_destino='Córdoba'))
        self.assertContains(r, '«Mudanza local» es dentro de Salta, y una de las direcciones queda en Córdoba.')
        # una provincia que no está en la lista no se acepta
        r = self.client.post('/pedidos/nuevo/', self.datos(provincia_destino='Narnia'))
        self.assertIn('provincia_destino', r.context['form'].errors)
        self.assertEqual(Pedido.objects.count(), antes)

    def test_el_formulario_ofrece_un_servicio_y_la_lista_de_objetos(self):
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/nuevo/')
        self.assertContains(r, 'type="radio"')
        self.assertContains(r, 'name="hora_servicio"')
        # el inventario se carga con la ventana «Agregar objeto», que busca en el catálogo
        self.assertContains(r, 'id="modalObjeto"')
        self.assertContains(r, 'id="buscarObjeto"')
        bolsos = {'id': int(id_obj('Bolsos y valijas')), 'nombre': 'Bolsos y valijas', 'clave': 'bolso y valija', 'otro': False}
        self.assertIn(bolsos, r.context['catalogo'])
        self.assertTrue(r.context['catalogo'][-1]['otro'])  # «Otro» al final
        self.assertContains(r, 'id="catalogo"')
        self.assertEqual(r.context['items_iniciales'], [])
        # la única lista de sugerencias es la de localidades de Salta: los objetos se eligen en la ventana
        self.assertContains(r, '<datalist', count=1)
        self.assertContains(r, '<datalist id="localidadesSalta">')
        self.assertNotContains(r, 'Peso total')

    def test_si_vuelve_con_errores_conserva_los_objetos_cargados(self):
        self.entrar(CLIENTE)
        r = self.client.post('/pedidos/nuevo/', self.datos(vehiculo='', **{
            'inv-1-objeto': id_obj('Otro'), 'inv-1-observacion': 'Piano — tiene ruedas'}))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['items_iniciales'], [
            {'objeto': str(id_obj('Heladera')), 'cantidad': '1', 'fragil': True, 'observacion': ''},
            {'objeto': str(id_obj('Otro')), 'cantidad': '10', 'fragil': False, 'observacion': 'Piano — tiene ruedas'}])

    def test_registra_con_adicionales_y_el_comprobante_los_lista(self):
        self.entrar(CLIENTE)
        embalaje = Servicio.objects.get(Tipo_servicio='Embalaje')
        self.client.post('/pedidos/nuevo/', self.datos(adicionales=[embalaje.id_servicio]))
        p = Pedido.objects.latest('id_pedido')
        self.assertEqual(p.total, 210000)  # 185.000 + 25.000 del embalaje
        self.assertEqual([d.idServicio for d in p.detalles.all()], [self.local, embalaje])
        r = self.client.get(f'/pedidos/{p.pk}/comprobante/')
        self.assertContains(r, 'Mudanza local')
        self.assertContains(r, 'Embalaje <i>(adicional)</i>', html=True)

    def test_el_formulario_separa_principales_de_adicionales(self):
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/nuevo/')
        principales = [str(s) for s in r.context['servicios']]
        adicionales = [str(s) for s in r.context['adicionales']]
        self.assertIn('Flete urbano', principales)
        self.assertNotIn('Embalaje', principales)
        self.assertIn('Embalaje', adicionales)
        self.assertContains(r, 'type="checkbox" name="adicionales"')
        self.assertContains(r, '>Embalaje — $25.000</label>')
        self.assertContains(r, 'data-precio="25000.00"')

    def test_la_ventana_de_objetos_es_una_lista_con_casillas(self):
        # todos los objetos como tarjetas con casilla: se tildan varios de una vez, y en cada uno se
        # ajusta la cantidad y si es frágil; «Otro» y «Editar» usan la vista de un solo objeto
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/nuevo/')
        self.assertContains(r, '¿Qué hay que llevar?')
        self.assertContains(r, 'Tocá todo lo que va en la mudanza y ajustá cuántos son.')
        self.assertContains(r, 'Agregar objetos</button>')
        self.assertContains(r, 'id="volverALista"')
        self.assertContains(r, 'id="resumenElegidos"')
        self.assertContains(r, 'vo-mini-cantidad')                       # la cantidad dentro de la tarjeta
        self.assertContains(r, 'data-paso-cantidad="1"')                 # y con «−» y «+» al editar uno
        self.assertNotContains(r, 'Agregar y cargar otro')               # ya no hace falta: se tildan varios
        self.assertNotContains(r, 'id="guardarYOtro"')

    def test_otro_con_observacion(self):
        self.entrar(CLIENTE)
        r = self.client.post('/pedidos/nuevo/', self.datos(**{
            'inv-0-objeto': id_obj('Otro'), 'inv-0-observacion': 'Piano vertical, se desarma'}))
        p = Pedido.objects.latest('id_pedido')
        self.assertRedirects(r, f'/pedidos/{p.pk}/', fetch_redirect_response=False)
        self.assertTrue(p.inventario.filter(idObjeto__nom_objeto='Otro',
                                            Observacion='Piano vertical, se desarma').exists())
        self.assertContains(self.client.get(r.url), 'Piano vertical, se desarma')
        self.assertContains(self.client.get(f'/pedidos/{p.pk}/comprobante/'), 'Piano vertical, se desarma')

    def test_un_nombre_escrito_a_mano_no_se_acepta(self):
        self.entrar(CLIENTE)
        antes = Pedido.objects.count()
        r = self.client.post('/pedidos/nuevo/', self.datos(**{'inv-0-objeto': 'Meza'}))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Pedido.objects.count(), antes)

    def test_error_de_reglas_vuelve_al_formulario_con_los_datos(self):
        self.entrar(CLIENTE)
        self.pedido_de(self.otro)  # ocupa AD-321-JK mañana
        antes = Pedido.objects.count()
        r = self.client.post('/pedidos/nuevo/', self.datos())
        self.assertEqual(r.status_code, 200)
        self.assertIn('vehiculo', r.context['form'].errors)
        self.assertContains(r, 'Av. Belgrano 100')
        self.assertEqual(Pedido.objects.count(), antes)

    def test_sin_objetos(self):
        self.entrar(CLIENTE)
        r = self.client.post('/pedidos/nuevo/', self.datos(**{
            'inv-TOTAL_FORMS': '1', 'inv-0-objeto': '', 'inv-0-cantidad': ''}))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['items'].non_form_errors() or r.context['items'].errors[0])

    def test_el_admin_no_registra(self):
        self.entrar(ADMIN)
        self.assertEqual(self.client.get('/pedidos/nuevo/').status_code, 403)

    def test_vehiculos_libres_en_json(self):
        self.entrar(CLIENTE)
        self.pedido_de(self.otro)  # ocupa AD-321-JK mañana de 9 a 19 (mudanza local)
        manana = (timezone.localdate() + timedelta(days=1)).isoformat()
        flete = Servicio.objects.get(Tipo_servicio='Flete urbano').pk

        def libres(hora):
            r = self.client.get('/pedidos/vehiculos-libres/', {'fecha': manana, 'hora': hora, 'servicio': flete})
            return r.json()

        r = libres('10:00')
        self.assertEqual([v['patente'] for v in r['vehiculos']], ['AE-123-CD'])
        self.assertEqual(r['vehiculos'][0]['capacidad_kg'], 5000.0)
        self.assertIn('capacidad_m3', r['vehiculos'][0])
        self.assertEqual([v['patente'] for v in libres('19:00')['vehiculos']], ['AD-321-JK', 'AE-123-CD'])
        self.assertEqual(self.client.get('/pedidos/vehiculos-libres/', {'fecha': 'mal'}).json(),
                         {'vehiculos': [], 'motivo': ''})
        sin_servicio = self.client.get('/pedidos/vehiculos-libres/', {'fecha': manana, 'hora': '10:00'}).json()
        self.assertEqual(sin_servicio['motivo'], 'Elegí el servicio para ver los vehículos libres.')


class AccionesTest(BaseVistas):
    def setUp(self):
        self.p = self.con_chofer(self.pedido_de(self.cliente))

    def test_el_admin_confirma_y_finaliza(self):
        self.entrar(ADMIN)
        self.assertRedirects(self.client.post(f'/pedidos/{self.p.pk}/confirmar/'), f'/pedidos/{self.p.pk}/')
        inicio = timezone.make_aware(datetime.combine(self.p.fecha_servicio, self.p.hora_servicio))
        with mock.patch('django.utils.timezone.now', return_value=inicio + timedelta(hours=1)):
            self.assertContains(self.client.get(f'/pedidos/{self.p.pk}/'), '/finalizar/')
            self.client.post(f'/pedidos/{self.p.pk}/finalizar/')
        self.assertEqual(Pedido.objects.get(pk=self.p.pk).estado, 'Finalizado')

    def test_antes_de_la_mudanza_no_hay_boton_finalizar(self):
        self.entrar(ADMIN)
        reglas.confirmar(self.p.pk)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertNotContains(r, '/finalizar/')
        self.assertContains(r, 'Se puede finalizar desde el')
        r = self.client.post(f'/pedidos/{self.p.pk}/finalizar/', follow=True)
        self.assertContains(r, 'La mudanza todavía no empezó')
        self.assertEqual(Pedido.objects.get(pk=self.p.pk).estado, 'Confirmado')

    def test_transicion_invalida_muestra_el_error(self):
        self.entrar(ADMIN)
        r = self.client.post(f'/pedidos/{self.p.pk}/finalizar/', follow=True)
        self.assertContains(r, 'No se puede finalizar')
        self.assertEqual(Pedido.objects.get(pk=self.p.pk).estado, 'Pendiente')

    def test_las_acciones_son_solo_por_post(self):
        self.entrar(ADMIN)
        self.assertEqual(self.client.get(f'/pedidos/{self.p.pk}/confirmar/').status_code, 405)

    def test_el_admin_anula_con_motivo(self):
        self.entrar(ADMIN)
        self.assertContains(self.client.get(f'/pedidos/{self.p.pk}/anular/'), 'Motivo')
        r = self.client.post(f'/pedidos/{self.p.pk}/anular/', {'motivo': 'Pedido duplicado'})
        self.assertRedirects(r, f'/pedidos/{self.p.pk}/')
        p = Pedido.objects.get(pk=self.p.pk)
        self.assertEqual((p.estado, p.motivo_anulacion, p.usuario_anulacion.DNI), ('Anulado', 'Pedido duplicado', ADMIN))

    def test_motivo_corto(self):
        self.entrar(ADMIN)
        r = self.client.post(f'/pedidos/{self.p.pk}/anular/', {'motivo': 'no'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('motivo', r.context['form'].errors)
        self.assertEqual(Pedido.objects.get(pk=self.p.pk).estado, 'Pendiente')

    def test_el_cliente_no_confirma_ni_anula(self):
        self.entrar(CLIENTE)
        self.assertEqual(self.client.post(f'/pedidos/{self.p.pk}/confirmar/').status_code, 403)
        self.assertEqual(self.client.post(f'/pedidos/{self.p.pk}/anular/', {'motivo': 'Me arrepentí'}).status_code, 403)
        self.assertEqual(Pedido.objects.get(pk=self.p.pk).estado, 'Pendiente')

    def test_un_cliente_con_ped_anular_no_anula_un_pedido_ajeno(self):
        from usuarios.models import Permiso, PermisoRol
        PermisoRol.objects.create(idRol=Rol.objects.get(nom_rol='Cliente'),
                                  idPermiso=Permiso.objects.get(nom_permiso='PED_ANULAR'))
        self.entrar(self.otro.DNI)
        self.assertEqual(self.client.get(f'/pedidos/{self.p.pk}/anular/').status_code, 404)
        r = self.client.post(f'/pedidos/{self.p.pk}/anular/', {'motivo': 'Lo anulo yo'})
        self.assertEqual(r.status_code, 404)
        p = Pedido.objects.get(pk=self.p.pk)
        self.assertEqual((p.estado, p.motivo_anulacion), ('Pendiente', None))

    def test_botones_segun_el_perfil(self):
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertContains(r, 'Confirmar')
        self.assertContains(r, 'Anular')
        self.entrar(CLIENTE)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertNotContains(r, '/confirmar/')
        self.assertNotContains(r, '/anular/')


class ComprobanteTest(BaseVistas):
    def setUp(self):
        self.p = self.pedido_de(self.cliente)

    def test_el_cliente_imprime_el_suyo(self):
        self.entrar(CLIENTE)
        r = self.client.get(f'/pedidos/{self.p.pk}/comprobante/')
        self.assertContains(r, f'Pedido N° {self.p.pk}')
        self.assertContains(r, 'Mudanza local')
        self.assertContains(r, '185.000,00')
        self.assertContains(r, 'de 09:00 a 19:00 (aprox.)')
        self.assertNotContains(r, 'Peso total')
        self.assertContains(r, 'window.print()')

    def test_el_comprobante_ajeno_da_404(self):
        ajeno = self.pedido_de(self.otro, dias=2)
        self.entrar(CLIENTE)
        self.assertEqual(self.client.get(f'/pedidos/{ajeno.pk}/comprobante/').status_code, 404)

    def test_muestra_la_anulacion(self):
        reglas.anular(self.p.pk, Usuario.objects.get(DNI=ADMIN), 'Pedido duplicado')
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.p.pk}/comprobante/')
        self.assertContains(r, 'ANULADO')
        self.assertContains(r, 'Pedido duplicado')

    def test_el_chofer_no_emite(self):
        self.entrar(CHOFER)
        self.assertEqual(self.client.get(f'/pedidos/{self.p.pk}/comprobante/').status_code, 403)


def registrar_y_confirmar(client, datos):
    """Crear cuenta completo: el formulario, el código que llega al correo y la confirmación."""
    import re
    from django.core import mail
    r = client.post('/registro/', datos)
    assert r.status_code == 302 and r['Location'] == '/registro/verificar/', r.status_code
    codigo = re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)
    return client.post('/registro/verificar/', {'codigo': codigo})


class RegistroClienteTest(BaseVistas):
    def datos(self, **cambios):
        d = {'dni': '33444555', 'apellido': 'Herrera', 'nombre': 'Juan Pablo', 'correo': 'JP@Mail.com',
             'telefono': '3874000000', 'clave': 'Cliente123!', 'clave2': 'Cliente123!'}
        d.update(cambios)
        return d

    def test_crea_la_cuenta_y_entra(self):
        r = registrar_y_confirmar(self.client, self.datos())
        self.assertRedirects(r, '/pedidos/')
        u = Usuario.objects.get(DNI=33444555)
        self.assertEqual(u.NombreUsuario, 'herreraj1')  # herreraj ya existe
        self.assertEqual((u.idRol.nom_rol, u.DebeCambiarClave, u.Correo), ('Cliente', False, 'jp@mail.com'))
        self.assertTrue(u.verificar_clave('Cliente123!'))
        self.assertNotEqual(u.Clave, 'Cliente123!')
        self.assertEqual(self.client.session['usuario_dni'], 33444555)

    def test_rechaza_repetidos_y_clave_debil(self):
        for cambios, campo in [({'dni': str(CLIENTE)}, 'dni'),
                               ({'correo': 'maria.gomez@ejemplo.com'}, 'correo'),
                               ({'clave': 'debil', 'clave2': 'debil'}, 'clave'),
                               ({'clave2': 'Otra123!'}, 'clave2')]:
            r = self.client.post('/registro/', self.datos(**cambios))
            self.assertEqual(r.status_code, 200, cambios)
            self.assertIn(campo, r.context['form'].errors, cambios)
        self.assertFalse(Usuario.objects.filter(DNI=33444555).exists())

    def test_el_login_ofrece_crear_cuenta(self):
        self.assertContains(self.client.get('/login/'), '/registro/')


class RevisionFinalTest(BaseVistas):
    def test_la_lista_se_ordena_por_columna_en_todas_las_paginas(self):
        self.entrar(ADMIN)
        self.pedido_de(self.cliente)
        self.pedido_de(self.otro, dias=2)
        totales = [p.total for p in self.client.get('/pedidos/', {'orden': '-total'}).context['pedidos']]
        self.assertEqual(totales, sorted(totales, reverse=True))
        totales = [p.total for p in self.client.get('/pedidos/', {'orden': 'total'}).context['pedidos']]
        self.assertEqual(totales, sorted(totales))
        # una columna que no existe se ignora (queda el orden de siempre: el más nuevo primero)
        ids = [p.pk for p in self.client.get('/pedidos/', {'orden': 'clave'}).context['pedidos']]
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.assertContains(self.client.get('/pedidos/'), 'data-ordenable="servidor"')

    def test_el_filtro_rechaza_un_rango_invertido(self):
        self.entrar(ADMIN)
        hoy = timezone.localdate()
        r = self.client.get('/pedidos/', {'desde': hoy + timedelta(days=5), 'hasta': hoy + timedelta(days=1)})
        self.assertIn('hasta', r.context['form'].errors)

    def test_no_se_ofrece_anular_un_pedido_ya_anulado(self):
        p = self.pedido_de(self.cliente)
        reglas.anular(p.pk, Usuario.objects.get(DNI=ADMIN), 'Pedido duplicado')
        self.entrar(ADMIN)
        self.assertRedirects(self.client.get(f'/pedidos/{p.pk}/anular/'), f'/pedidos/{p.pk}/')

    def test_registro_con_sesion_abierta_redirige(self):
        self.entrar(CLIENTE)
        self.assertRedirects(self.client.get('/registro/'), '/pedidos/')

    def test_registro_rota_la_sesion(self):
        s = self.client.session
        s['visita'] = 1
        s.save()
        antes = self.client.session.session_key
        datos = RegistroClienteTest.datos(self, dni='33444555')
        registrar_y_confirmar(self.client, datos)
        self.assertNotEqual(self.client.session.session_key, antes)
        self.assertEqual(self.client.session['usuario_dni'], 33444555)


class DescargasPdfTest(BaseVistas):
    def setUp(self):
        self.mio = self.pedido_de(self.cliente)
        self.ajeno = self.pedido_de(self.otro, dias=2)

    def assertEsPdf(self, r, nombre):
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertEqual(r['Content-Disposition'], f'attachment; filename="{nombre}"')
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_comprobante_en_pdf(self):
        self.entrar(CLIENTE)
        r = self.client.get(f'/pedidos/{self.mio.pk}/comprobante/pdf/')
        self.assertEsPdf(r, f'Comprobante-pedido-{self.mio.pk}.pdf')

    def test_comprobante_ajeno_da_404(self):
        self.entrar(CLIENTE)
        self.assertEqual(self.client.get(f'/pedidos/{self.ajeno.pk}/comprobante/pdf/').status_code, 404)

    def test_el_chofer_no_descarga_el_comprobante(self):
        self.entrar(CHOFER)
        self.assertEqual(self.client.get(f'/pedidos/{self.mio.pk}/comprobante/pdf/').status_code, 403)

    def test_botones_de_descarga(self):
        self.entrar(CLIENTE)
        self.assertContains(self.client.get(f'/pedidos/{self.mio.pk}/comprobante/'),
                            f'/pedidos/{self.mio.pk}/comprobante/pdf/')
        self.assertContains(self.client.get(f'/pedidos/{self.mio.pk}/'), f'/pedidos/{self.mio.pk}/comprobante/pdf/')
        self.assertContains(self.client.get('/pedidos/', {'estado': 'Pendiente'}),
                            '/pedidos/descargar/?estado=Pendiente')

    def test_lista_en_pdf_con_los_filtros(self):
        self.entrar(ADMIN)
        r = self.client.get('/pedidos/descargar/', {'estado': 'Pendiente', 'servicio': self.local.id_servicio})
        self.assertEsPdf(r, 'Pedidos.pdf')
        self.assertEqual(sorted(p.pk for p in r.context['pedidos']), sorted([self.mio.pk, self.ajeno.pk]))
        self.assertIn(('Estado', 'Pendiente'), r.context['filtros_usados'])

    def test_el_cliente_descarga_solo_los_suyos(self):
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/descargar/')
        ids = [p.pk for p in r.context['pedidos']]
        self.assertIn(self.mio.pk, ids)
        self.assertNotIn(self.ajeno.pk, ids)

    def test_la_lista_pdf_pide_sesion_y_permiso(self):
        self.assertRedirects(self.client.get('/pedidos/descargar/'), '/login/')
        self.entrar(CHOFER)
        self.assertEqual(self.client.get('/pedidos/descargar/').status_code, 403)


class VencidosPantallaTest(BaseVistas):
    def setUp(self):
        self.p = self.pedido_de(self.cliente)
        Pedido.objects.filter(pk=self.p.pk).update(fecha_servicio=timezone.localdate() - timedelta(days=2))

    def test_la_lista_avisa_y_filtra(self):
        self.entrar(ADMIN)
        r = self.client.get('/pedidos/')
        self.assertContains(r, '<b>1</b><span>Vencidos</span>')
        self.assertContains(r, 'href="/pedidos/?estado=Vencido"')
        r = self.client.get('/pedidos/', {'estado': 'Vencido'})
        self.assertEqual([p.pk for p in r.context['pedidos']], [self.p.pk])

    def test_el_detalle_no_ofrece_confirmar(self):
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertContains(r, 'Pedido vencido')
        self.assertNotContains(r, f'action="/pedidos/{self.p.pk}/confirmar/"')
        self.client.post(f'/pedidos/{self.p.pk}/confirmar/')
        self.p.refresh_from_db()
        self.assertEqual(self.p.estado, 'Pendiente')

    def test_el_cliente_ve_la_marca_pero_no_el_aviso_general(self):
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/')
        self.assertContains(r, '>Vencido</span>')
        self.assertNotContains(r, 'Ver vencidos')


class AvisosPantallaTest(BaseVistas):
    def test_la_lista_muestra_los_tres_avisos(self):
        hecho = self.pedido_de(self.cliente)
        reglas.confirmar(self.con_chofer(hecho).pk)
        Pedido.objects.filter(pk=hecho.pk).update(fecha_servicio=timezone.localdate() - timedelta(days=1))
        self.pedido_de(self.otro, dias=2)  # pendiente cercano
        vencido = self.pedido_de(self.otro, dias=5, patente='AE-123-CD')
        Pedido.objects.filter(pk=vencido.pk).update(fecha_servicio=timezone.localdate() - timedelta(days=3))
        self.entrar(ADMIN)
        r = self.client.get('/pedidos/')
        self.assertContains(r, '<b>1</b><span>Para finalizar</span>')  # las tarjetas de aviso
        self.assertContains(r, 'href="/pedidos/?estado=Para%20finalizar"')
        self.assertContains(r, 'href="/pedidos/?estado=Por%20confirmar"')
        self.assertContains(r, 'href="/pedidos/?estado=Vencido"')
        self.assertContains(r, '>Para finalizar</span>')

    def test_el_cliente_no_ve_los_avisos_de_la_empresa(self):
        """«Para finalizar», «Atrasadas», «Sin chofer»... son del trabajo de la empresa: el cliente
        filtra solo por los cuatro estados del pedido y no ve esas etiquetas."""
        hecho = self.pedido_de(self.cliente)
        reglas.confirmar(self.con_chofer(hecho).pk)
        Pedido.objects.filter(pk=hecho.pk).update(fecha_servicio=timezone.localdate() - timedelta(days=1))
        self.entrar(CLIENTE)
        for url in ('/pedidos/', f'/pedidos/{hecho.pk}/'):
            r = self.client.get(url)
            self.assertNotContains(r, 'Para finalizar')
            self.assertNotContains(r, 'Sin chofer')
            self.assertNotContains(r, 'Atrasadas')
        self.assertContains(self.client.get('/pedidos/'), '<option value="Finalizado">')
        # pedirlo a mano por la URL no filtra nada: el filtro se descarta
        self.assertContains(self.client.get('/pedidos/?estado=Para+finalizar'), f'>{hecho.pk}<')

    def test_sin_avisos_no_muestra_nada(self):
        self.entrar(ADMIN)
        r = self.client.get('/pedidos/')
        self.assertNotContains(r, 'Ver para finalizar')
        self.assertNotContains(r, 'Ver por confirmar')


class AsignarPantallaTest(BaseVistas):
    def setUp(self):
        self.p = self.pedido_de(self.cliente)
        self.chofer = Usuario.objects.get(DNI=CHOFER)
        self.ayudante = Usuario.objects.get(DNI=38999888)

    def test_sin_chofer_el_detalle_lleva_a_asignar(self):
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertContains(r, 'Asignar personal para confirmar')
        self.assertNotContains(r, f'action="/pedidos/{self.p.pk}/confirmar/"')

    def test_asignar_y_despues_confirmar(self):
        self.entrar(ADMIN)
        r = self.client.post(f'/pedidos/{self.p.pk}/asignar/', {'chofer': self.chofer.pk, 'ayudantes': [self.ayudante.pk]})
        self.assertRedirects(r, f'/pedidos/{self.p.pk}/')
        detalle = self.client.get(f'/pedidos/{self.p.pk}/')
        self.assertContains(detalle, 'Luciana Fernandez')
        self.assertContains(detalle, f'action="/pedidos/{self.p.pk}/confirmar/"')
        self.client.post(f'/pedidos/{self.p.pk}/confirmar/')
        self.assertEqual(Pedido.objects.get(pk=self.p.pk).estado, 'Confirmado')

    def test_el_formulario_solo_ofrece_personal_libre(self):
        self.entrar(ADMIN)
        otro = self.pedido_de(self.otro, patente='AE-123-CD')
        reglas.asignar_personal(otro.pk, self.chofer.pk)
        r = self.client.get(f'/pedidos/{self.p.pk}/asignar/')
        self.assertNotIn(self.chofer, r.context['form'].fields['chofer'].queryset)
        self.assertContains(r, 'No hay choferes libres en ese horario')

    def test_sugiere_el_chofer_del_vehiculo(self):
        from usuarios.models import Vehiculo
        Vehiculo.objects.filter(pk='AD-321-JK').update(chofer_asignado=self.chofer)
        self.entrar(ADMIN)
        r = self.client.get(f'/pedidos/{self.p.pk}/asignar/')
        self.assertEqual(r.context['form'].initial['chofer'], self.chofer.pk)
        self.assertContains(r, 'el chofer habitual del vehículo')

    def test_el_cliente_no_asigna(self):
        self.entrar(CLIENTE)
        self.assertEqual(self.client.get(f'/pedidos/{self.p.pk}/asignar/').status_code, 403)

    def test_el_portal_muestra_las_mudanzas_asignadas_sin_precios(self):
        reglas.asignar_personal(self.p.pk, self.chofer.pk, [self.ayudante.pk])
        for dni in (CHOFER, 38999888):
            self.entrar(dni)
            Usuario.objects.filter(DNI=dni).update(DebeCambiarClave=False)
            r = self.client.get('/portal/')
            self.assertEqual(list(r.context['mudanzas']), [self.p])
            self.assertContains(r, 'Origen 1')
            self.assertContains(r, 'Cajas')
            self.assertNotContains(r, '$')


class FechaYHoraTest(BaseVistas):
    """El calendario arranca hoy y llega a un año; la hora se elige de una lista de 15 en 15 minutos."""

    def test_el_formulario_trae_calendario_y_lista_de_horas(self):
        self.entrar(CLIENTE)
        r = self.client.get('/pedidos/nuevo/')
        hoy = timezone.localdate()
        self.assertContains(r, f'data-min="{hoy.isoformat()}"')
        self.assertContains(r, f'data-max="{(hoy + timedelta(days=reglas.MAX_DIAS_ADELANTO)).isoformat()}"')
        self.assertContains(r, 'data-calendario')
        self.assertContains(r, '<option value="" selected>Elegí la hora</option>', html=True)
        self.assertContains(r, '<option value="09:15">09:15</option>', html=True)
        self.assertContains(r, '<option value="23:45">23:45</option>', html=True)
        self.assertEqual(len(r.context['form'].fields['hora_servicio'].widget.choices), 1 + 24 * 4)
        self.assertNotContains(r, 'type="time"')  # ya no el control del navegador

    def test_modificar_conserva_una_hora_fuera_de_la_lista(self):
        p = self.pedido_de(self.cliente, dias=5)
        Pedido.objects.filter(pk=p.pk).update(hora_servicio=time(17, 25))
        self.entrar(CLIENTE)
        r = self.client.get(f'/pedidos/{p.pk}/modificar/')
        self.assertContains(r, '<option value="17:25" selected>17:25</option>', html=True)

    def test_la_hora_elegida_llega_bien_al_servidor(self):
        self.entrar(CLIENTE)
        manana = timezone.localdate() + timedelta(days=2)
        r = self.client.post('/pedidos/nuevo/', {
            'fecha_servicio': manana.isoformat(), 'hora_servicio': '10:30', 'calle_origen': 'Origen 1', 'localidad_origen': 'Salta', 'provincia_origen': 'Salta',
            'calle_destino': 'Destino 2', 'localidad_destino': 'Salta', 'provincia_destino': 'Salta', 'servicio': self.local.id_servicio, 'vehiculo': 'AD-321-JK',
            'inv-TOTAL_FORMS': 1, 'inv-INITIAL_FORMS': 0, 'inv-MIN_NUM_FORMS': 1, 'inv-MAX_NUM_FORMS': 50,
            'inv-0-objeto': Objeto.objects.get(nom_objeto='Cajas').pk, 'inv-0-cantidad': 2})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Pedido.objects.latest('pk').hora_servicio, time(10, 30))

    def test_una_fecha_pasada_igual_la_rechaza_el_servidor(self):
        self.entrar(CLIENTE)
        r = self.client.post('/pedidos/nuevo/', {
            'fecha_servicio': (timezone.localdate() - timedelta(days=1)).isoformat(), 'hora_servicio': '10:30',
            'calle_origen': 'Origen 1', 'localidad_origen': 'Salta', 'provincia_origen': 'Salta', 'calle_destino': 'Destino 2', 'localidad_destino': 'Salta', 'provincia_destino': 'Salta', 'servicio': self.local.id_servicio, 'vehiculo': 'AD-321-JK',
            'inv-TOTAL_FORMS': 1, 'inv-INITIAL_FORMS': 0, 'inv-MIN_NUM_FORMS': 1, 'inv-MAX_NUM_FORMS': 50,
            'inv-0-objeto': Objeto.objects.get(nom_objeto='Cajas').pk, 'inv-0-cantidad': 2})
        self.assertContains(r, 'tiene que ser de hoy en adelante')


class LineaDeEstadoYTarjetasTest(BaseVistas):
    def linea(self, pedido):
        import re
        html = self.client.get(f'/pedidos/{pedido.pk}/').content.decode()
        return re.findall(r'<li class="([^"]*)"(?: aria-current="step")?>\s*<span class="linea-estado-punto">', html)

    def test_cada_estado_marca_su_paso(self):
        self.entrar(self.cliente.DNI)
        p = self.pedido_de(self.cliente)
        self.assertEqual(self.linea(p), ['actual', '', '', ''])                       # pendiente
        reglas.confirmar(self.con_chofer(p).pk)
        self.assertEqual(self.linea(p), ['hecho', 'actual', '', ''])                  # confirmado
        Pedido.objects.filter(pk=p.pk).update(inicio_real=timezone.now())
        self.assertEqual(self.linea(p), ['hecho', 'hecho', 'actual', ''])             # en curso
        Pedido.objects.filter(pk=p.pk).update(estado=Pedido.FINALIZADO, fin_real=timezone.now())
        self.assertEqual(self.linea(p), ['hecho', 'hecho', 'hecho', 'hecho actual'])  # finalizado

    def test_un_anulado_no_la_muestra(self):
        self.entrar(self.cliente.DNI)
        p = self.pedido_de(self.cliente)
        Pedido.objects.filter(pk=p.pk).update(estado=Pedido.ANULADO)
        self.assertNotContains(self.client.get(f'/pedidos/{p.pk}/'), 'class="linea-estado')

    def test_la_lista_trae_tarjetas_para_el_celular(self):
        p = self.pedido_de(self.cliente)
        self.entrar(self.cliente.DNI)
        r = self.client.get('/pedidos/')
        self.assertContains(r, 'class="card-panel bg-white p-0 overflow-auto d-none d-md-block"')  # la tabla
        self.assertContains(r, '<ul class="list-unstyled d-md-none mb-0"')                        # las tarjetas
        self.assertContains(r, f'aria-label="Ver el pedido N° {p.pk}"')


class PaginacionListaTest(BaseVistas):
    def test_de_a_25_y_conserva_los_filtros(self):
        from pedidos.views import POR_PAGINA
        # pedidos directos (sin pasar por las reglas de disponibilidad) para llegar a más de una página
        base = self.pedido_de(self.cliente)
        for _ in range(POR_PAGINA + 2):
            base.pk = None
            base.save()
        self.entrar(ADMIN)
        r = self.client.get('/pedidos/', {'estado': 'Pendiente'})
        self.assertEqual(len(r.context['pedidos']), POR_PAGINA)
        self.assertContains(r, 'Página 1 de 2')
        self.assertContains(r, 'href="?estado=Pendiente&amp;pagina=2"')
        r = self.client.get('/pedidos/', {'estado': 'Pendiente', 'pagina': 2})
        self.assertEqual(len(r.context['pedidos']), 3)
