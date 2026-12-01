import json
import re
from decimal import Decimal, InvalidOperation
from datetime import timedelta

from django import forms
from django.templatetags.static import static
from django.db import transaction
from django.utils import timezone

from django.db.models import Case, IntegerField, Q, Value, When

from usuarios.models import (Material, Objeto, Pedido, PersonalPedido, RecursoAsignado, Reprogramacion, Rol,
                             Servicio, Usuario, Vehiculo)
from usuarios import validaciones
from usuarios.utils import hash_password, nombre_usuario_libre, validate_strong_password
from . import provincias, reglas


def con_bootstrap(form):
    """Las mismas clases que usa el CRUD de vehículos."""
    for field in form.fields.values():
        w = field.widget
        if isinstance(w, (forms.CheckboxInput, forms.CheckboxSelectMultiple, forms.RadioSelect)):
            continue
        w.attrs.setdefault('class', 'form-select' if isinstance(w, forms.Select) else 'form-control')


# ---- fecha y hora del pedido: un calendario y una lista de horas, sin días ni horas pasadas ----
PASO_MINUTOS = 15


def _hhmm(valor):
    """'09:30' a partir de un time, de '09:30:00' o de '09:30'; '' si no hay nada."""
    if not valor:
        return ''
    return valor.strftime('%H:%M') if hasattr(valor, 'strftime') else str(valor)[:5]


class SelectorHora(forms.Select):
    """La hora de inicio en una lista de 15 en 15 minutos, en formato de 24 horas (00:00 a 23:45).
    Reemplaza al control de hora del navegador, que mostraba «--:-- -----» y «a. m. / p. m.»."""
    def format_value(self, value):
        return [_hhmm(value)]


def opciones_de_hora(actual=''):
    horas = [f'{h:02d}:{m:02d}' for h in range(24) for m in range(0, 60, PASO_MINUTOS)]
    if actual and actual not in horas:  # un pedido viejo con otra hora (17:25) la conserva
        horas = sorted(horas + [actual])
    return [('', 'Elegí la hora')] + [(h, h) for h in horas]


def campo_fecha(etiqueta):
    """Fecha con calendario (fecha_hora.js). Sin JavaScript igual acepta «2026-11-20»."""
    return forms.DateField(label=etiqueta, widget=forms.DateInput(
        attrs={'data-calendario': '', 'autocomplete': 'off', 'placeholder': 'Elegí el día'}, format='%Y-%m-%d'))


def filtro_fecha(no_antes_de=None):
    """Fecha de un filtro (pedidos, auditoría): el mismo calendario, sin límites porque ahí sirven
    los días pasados, y con la fecha corta (07/11/2026) para que entre en la columna. «Hasta» no
    deja elegir un día anterior a «Desde»."""
    attrs = {'data-calendario': '', 'data-formato': 'd/m/Y', 'autocomplete': 'off', 'placeholder': 'Cualquier día'}
    if no_antes_de:
        attrs['data-no-antes-de'] = no_antes_de
    return forms.DateInput(attrs=attrs, format='%Y-%m-%d')


def campo_hora(etiqueta):
    return forms.TimeField(label=etiqueta, widget=SelectorHora(attrs={'data-hora-de': 'id_fecha_servicio'}))


def preparar_fecha_y_hora(form):
    """El calendario arranca hoy y llega a un año (la misma regla que reglas._validar_fecha), y la
    lista de horas conserva la hora que ya tenía el pedido. Las horas que ya pasaron, si el día
    es hoy, las apaga fecha_hora.js; el servidor igual lo vuelve a revisar."""
    hoy = timezone.localdate()
    hasta = hoy + timedelta(days=reglas.MAX_DIAS_ADELANTO)
    form.fields['fecha_servicio'].widget.attrs.update({'data-min': hoy.isoformat(), 'data-max': hasta.isoformat()})
    marcar_dias_cerrados(form.fields['fecha_servicio'])
    actual = form.data.get(form.add_prefix('hora_servicio')) if form.is_bound else form.initial.get('hora_servicio')
    form.fields['hora_servicio'].widget.choices = opciones_de_hora(_hhmm(actual))


def marcar_dias_cerrados(campo):
    """Los días que la empresa no trabaja salen en gris en el calendario (fecha_hora.js), con el motivo,
    y debajo se dice cuáles son. El servidor igual lo vuelve a revisar (reglas._validar_fecha)."""
    hoy = timezone.localdate()
    cerrados = reglas.dias_cerrados(hoy, hoy + timedelta(days=reglas.MAX_DIAS_ADELANTO))
    if cerrados:
        proximos = reglas.proximos_cierres()[:3]
        campo.widget.attrs['data-cerrados'] = json.dumps({d.isoformat(): m for d, m in cerrados.items()})
        campo.widget.attrs['data-cerrados-texto'] = 'La empresa no trabaja ' + ', '.join(
            f'{c.periodo} ({c.motivo})' for c in proximos) + ': esos días salen en gris.'


class CerrarDiasForm(forms.Form):
    """Cerrar unos días (la empresa no trabaja). Las reglas están en reglas.cerrar_dias."""
    desde = campo_fecha('Desde')
    hasta = forms.DateField(label='Hasta (si es un solo día, dejalo vacío)', required=False, widget=forms.DateInput(
        attrs={'data-calendario': '', 'data-no-antes-de': 'id_desde', 'autocomplete': 'off',
               'placeholder': 'El mismo día'}, format='%Y-%m-%d'))
    motivo = forms.CharField(label='Motivo', max_length=60, widget=forms.TextInput(
        attrs={'placeholder': 'Ej.: Día libre', 'autocomplete': 'off', 'data-validar': 'texto'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        hoy = timezone.localdate()
        for nombre in ('desde', 'hasta'):
            self.fields[nombre].widget.attrs.update(
                {'data-min': hoy.isoformat(), 'data-max': (hoy + timedelta(days=reglas.MAX_DIAS_ADELANTO)).isoformat()})
            marcar_dias_cerrados(self.fields[nombre])
            self.fields[nombre].widget.attrs.pop('data-cerrados-texto', None)
        con_bootstrap(self)


class PatenteField(forms.ModelChoiceField):
    """En el filtro alcanza con la patente (la descripción larga no entra en la columna)."""
    def label_from_instance(self, v):
        return v.patente


class FiltroPedidosForm(forms.Form):
    desde = forms.DateField(required=False, label='Desde', widget=filtro_fecha())
    hasta = forms.DateField(required=False, label='Hasta', widget=filtro_fecha(no_antes_de='id_desde'))
    estado = forms.ChoiceField(required=False, label='Estado',
                               choices=[('', 'Todos')] + Pedido.ESTADOS
                                       + [(reglas.ATRASADA, 'Atrasadas'), (reglas.VENCIDO, 'Vencidos'), (reglas.PARA_FINALIZAR, 'Para finalizar'),
                                          (reglas.POR_CONFIRMAR, 'Por confirmar'), (reglas.SIN_CHOFER, 'Sin chofer')])
    servicio = forms.ModelChoiceField(required=False, label='Servicio', empty_label='Todos',
                                      queryset=Servicio.objects.order_by('Tipo_servicio'))
    cliente = forms.ModelChoiceField(required=False, label='Cliente', empty_label='Todos',
                                     queryset=Usuario.objects.filter(idRol__nom_rol='Cliente')
                                                             .order_by('Apellido', 'Nombre'))
    vehiculo = PatenteField(required=False, label='Vehículo', empty_label='Todos',
                            queryset=Vehiculo.objects.order_by('patente'))

    def __init__(self, *args, ve_todos=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not ve_todos:
            del self.fields['cliente']
            del self.fields['vehiculo']
            # los avisos (atrasadas, vencidos, para finalizar...) son del trabajo de la empresa:
            # al cliente solo se le ofrecen los cuatro estados del pedido
            self.fields['estado'].choices = [('', 'Todos')] + Pedido.ESTADOS
        con_bootstrap(self)

    def clean(self):
        d = super().clean()
        if d.get('desde') and d.get('hasta') and d['desde'] > d['hasta']:
            self.add_error('hasta', 'La fecha «Hasta» no puede ser anterior a «Desde».')
        return d

    def filtros(self):
        d = self.cleaned_data
        return {'desde': d.get('desde'), 'hasta': d.get('hasta'), 'estado': d.get('estado') or None,
                'id_servicio': d['servicio'].id_servicio if d.get('servicio') else None,
                'id_cliente': d['cliente'].id_usuario if d.get('cliente') else None,
                'patente': d['vehiculo'].patente if d.get('vehiculo') else None}


class VehiculoField(forms.ModelChoiceField):
    def label_from_instance(self, v):
        return (f'{v.patente} · {v.tipo_vehiculo} · {v.marca_modelo} · '
                f'hasta {v.capacidad_kg:.0f} kg / {v.capacidad_m3:.0f} m³')


# el listado oficial de localidades por provincia que se sugiere al escribir la localidad
LOCALIDADES_URL = static('datos/localidades_ar.json') + '?v=1'


class PedidoForm(forms.Form):
    """Solo convierte tipos; las reglas (fecha, hora, disponibilidad) están en reglas.py."""
    fecha_servicio = campo_fecha('Fecha de la mudanza')
    hora_servicio = campo_hora('Hora de inicio')
    # cada dirección en tres partes: la provincia de una lista (así no hay que adivinarla), la localidad
    # (con las de Salta como sugerencia) y la calle. Se guardan juntas: «Belgrano 100, El Carril, Salta».
    # la provincia y la localidad se eligen con un mini menú (mini_menu.js): la provincia con un buscador y
    # la localidad con las del listado oficial de esa provincia, que aparecen mientras se escribe
    provincia_origen = forms.ChoiceField(label='Provincia', initial=provincias.SALTA,
                                         choices=[(p, p) for p in provincias.PROVINCIAS], widget=forms.Select(
                                             attrs={'data-mini-menu': '', 'data-buscar': 'Buscar provincia…'}))
    localidad_origen = forms.CharField(max_length=60, label='Localidad', widget=forms.TextInput(
        attrs={'autocomplete': 'off', 'placeholder': 'Por ejemplo, Cerrillos', 'data-sugerencias': '',
               'data-provincia': 'provincia_origen', 'data-localidades-url': LOCALIDADES_URL}))
    calle_origen = forms.CharField(max_length=100, label='Calle y número', widget=forms.TextInput(
        attrs={'placeholder': 'Por ejemplo, Av. Belgrano 1250', 'data-lado': 'origen'}))
    provincia_destino = forms.ChoiceField(label='Provincia', initial=provincias.SALTA,
                                          choices=[(p, p) for p in provincias.PROVINCIAS], widget=forms.Select(
                                              attrs={'data-mini-menu': '', 'data-buscar': 'Buscar provincia…'}))
    localidad_destino = forms.CharField(max_length=60, label='Localidad', widget=forms.TextInput(
        attrs={'autocomplete': 'off', 'placeholder': 'Por ejemplo, Cerrillos', 'data-sugerencias': '',
               'data-provincia': 'provincia_destino', 'data-localidades-url': LOCALIDADES_URL}))
    calle_destino = forms.CharField(max_length=100, label='Calle y número', widget=forms.TextInput(
        attrs={'placeholder': 'Por ejemplo, Av. Belgrano 1250', 'data-lado': 'destino'}))
    servicio = forms.ModelChoiceField(queryset=Servicio.objects.none(), label='Servicio',
                                      widget=forms.RadioSelect, empty_label=None)
    adicionales = forms.ModelMultipleChoiceField(queryset=Servicio.objects.none(), required=False,
                                                 label='Adicionales', widget=forms.CheckboxSelectMultiple)
    vehiculo = VehiculoField(queryset=Vehiculo.objects.none(), label='Vehículo',
                             empty_label='Elegí primero la fecha, la hora y el servicio')
    # el punto exacto de cada dirección: lo completa el mapa (elegir_direccion.js) y se borra si la
    # persona vuelve a escribir la dirección a mano
    lat_origen = forms.FloatField(required=False, widget=forms.HiddenInput)
    lon_origen = forms.FloatField(required=False, widget=forms.HiddenInput)
    lat_destino = forms.FloatField(required=False, widget=forms.HiddenInput)
    lon_destino = forms.FloatField(required=False, widget=forms.HiddenInput)

    LADOS = ('origen', 'destino')

    @staticmethod
    def direcciones_iniciales(origen, destino):
        """Para modificar un pedido: cada dirección guardada separada en sus tres partes."""
        iniciales = {}
        for lado, texto in zip(PedidoForm.LADOS, (origen, destino)):
            calle, localidad, provincia = provincias.partes(texto)
            iniciales.update({f'calle_{lado}': calle, f'localidad_{lado}': localidad, f'provincia_{lado}': provincia})
        return iniciales

    def _limpiar_localidad(self, lado):
        texto = ' '.join((self.cleaned_data.get(f'localidad_{lado}') or '').split())
        provincia = self.cleaned_data.get(f'provincia_{lado}')
        if provincias.es_localidad_oficial(texto, provincia):  # «Armstrong» o «El 49» son reales
            return provincias.localidad_prolija(texto, provincia)
        if validaciones.letras(texto) < 3 or validaciones.repite_letras(texto, 4):
            raise forms.ValidationError('Escribí la localidad, por ejemplo Cerrillos.')
        if validaciones.sin_sentido(texto):
            raise forms.ValidationError(validaciones.mensaje_sin_sentido(texto, 'la localidad'))
        return provincias.localidad_prolija(texto, self.cleaned_data.get(f'provincia_{lado}'))

    def _limpiar_calle(self, lado):
        texto = ' '.join((self.cleaned_data.get(f'calle_{lado}') or '').split())
        if len(texto) < 3 or not reglas._con_palabras(texto):
            raise forms.ValidationError(reglas._que_falla(texto, 'la calle', 'Escribí la calle y el número, por ejemplo Av. Belgrano 1250.'))
        return texto

    def clean_localidad_origen(self):
        return self._limpiar_localidad('origen')

    def clean_localidad_destino(self):
        return self._limpiar_localidad('destino')

    def clean_calle_origen(self):
        return self._limpiar_calle('origen')

    def clean_calle_destino(self):
        return self._limpiar_calle('destino')

    def clean(self):
        datos = super().clean()
        # las tres partes forman la dirección que usan las reglas y se guarda en el pedido
        for lado in self.LADOS:
            partes = [datos.get(f'{p}_{lado}') for p in ('calle', 'localidad', 'provincia')]
            if all(partes):
                datos[lado] = provincias.componer(*partes)
        return datos

    def add_error(self, field, error):
        # las reglas hablan de «origen» y «destino»: el error se muestra debajo de la calle
        if field in self.LADOS:
            field = f'calle_{field}'
        super().add_error(field, error)

    def puntos(self):
        """{'origen': (lat, lon) o None, 'destino': ...} para las reglas."""
        d = self.cleaned_data
        return {lado: (d[f'lat_{lado}'], d[f'lon_{lado}'])
                if d.get(f'lat_{lado}') is not None and d.get(f'lon_{lado}') is not None else None
                for lado in ('origen', 'destino')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        activos = Servicio.objects.filter(Activo=True).order_by('Tipo_servicio')
        self.fields['servicio'].queryset = activos.filter(Categoria=Servicio.PRINCIPAL)
        self.fields['adicionales'].queryset = activos.filter(Categoria=Servicio.ADICIONAL)
        self.fields['vehiculo'].queryset = Vehiculo.objects.filter(estado='Disponible').order_by('patente')
        preparar_fecha_y_hora(self)
        con_bootstrap(self)


def objetos_para_elegir():
    """El catálogo activo en orden alfabético, con «Otro» al final."""
    return (Objeto.objects.filter(Activo=True)
            .annotate(al_final=Case(When(nom_objeto=Objeto.OTRO, then=Value(1)), default=Value(0),
                                    output_field=IntegerField()))
            .order_by('al_final', 'nom_objeto'))


class ItemInventarioForm(forms.Form):
    # Se elige del catálogo: no se escribe el nombre (ver reglas._validar_items)
    objeto = forms.ModelChoiceField(queryset=Objeto.objects.none(), label='Objeto', empty_label='Elegí un objeto')
    cantidad = forms.IntegerField(min_value=1, max_value=reglas.MAX_CANTIDAD, label='Cantidad')
    fragil = forms.BooleanField(required=False, label='Frágil')
    observacion = forms.CharField(max_length=reglas.MAX_OBSERVACION, required=False, label='Observación',
                                  widget=forms.TextInput(attrs={'placeholder': 'Ej.: se desarma, tiene vidrio'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['objeto'].queryset = objetos_para_elegir()
        con_bootstrap(self)


InventarioFormSet = forms.formset_factory(ItemInventarioForm, extra=0, min_num=1,
                                          validate_min=True, max_num=50, validate_max=True)


class ReprogramarForm(forms.Form):
    """Solo convierte tipos; lo que decide si el horario sirve está en reglas.reprogramar."""
    fecha_servicio = campo_fecha('Fecha nueva')
    hora_servicio = campo_hora('Hora nueva')
    vehiculo = VehiculoField(queryset=Vehiculo.objects.none(), label='Vehículo', empty_label=None)
    motivo = forms.ChoiceField(choices=[('', 'Elegí el motivo')] + Reprogramacion.MOTIVOS, label='Motivo')
    observacion = forms.CharField(max_length=reglas.MAX_OBSERVACION, required=False, label='Observación',
                                  widget=forms.TextInput(attrs={'autocomplete': 'off',
                                                                'placeholder': 'Opcional; con «Otro», contá el motivo'}))
    chofer = forms.ModelChoiceField(queryset=Usuario.objects.none(), required=False, label='Chofer',
                                    empty_label='Dejar el que tiene')
    quitar_ocupados = forms.BooleanField(required=False, label='Si alguien del personal no está libre en el '
                                                                'horario nuevo, sacarlo del pedido')

    def __init__(self, *args, pedido, **kwargs):
        super().__init__(*args, **kwargs)
        # se controla en reglas.reprogramar que esté libre en el horario nuevo
        self.fields['chofer'].queryset = Usuario.objects.filter(
            Activo=True, idRol__nom_rol=reglas.ROL_CHOFER).order_by('Apellido', 'Nombre')
        self.fields['chofer'].label_from_instance = lambda u: f'{u.Apellido}, {u.Nombre}'
        # los disponibles, más el que ya tiene (aunque ahora esté en mantenimiento)
        self.fields['vehiculo'].queryset = Vehiculo.objects.filter(
            Q(estado='Disponible') | Q(pk=pedido.patente_vehiculo_id)).order_by('patente')
        preparar_fecha_y_hora(self)
        con_bootstrap(self)
        self.fields['quitar_ocupados'].widget.attrs['class'] = 'form-check-input'


class ServiciosPedidoForm(forms.Form):
    """Editar el principal y los adicionales de un pedido (las reglas, en reglas.editar_servicios)."""
    servicio = forms.ModelChoiceField(queryset=Servicio.objects.none(), label='Servicio principal',
                                      widget=forms.RadioSelect, empty_label=None)
    adicionales = forms.ModelMultipleChoiceField(queryset=Servicio.objects.none(), required=False,
                                                 label='Adicionales', widget=forms.CheckboxSelectMultiple)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        activos = Servicio.objects.filter(Activo=True).order_by('Tipo_servicio')
        self.fields['servicio'].queryset = activos.filter(Categoria=Servicio.PRINCIPAL)
        self.fields['adicionales'].queryset = activos.filter(Categoria=Servicio.ADICIONAL)
        self.fields['servicio'].label_from_instance = lambda s: f'{s.Tipo_servicio} — ${s.Precio_base:,.0f} · {s.Duracion_horas} h'.replace(',', '.')
        self.fields['adicionales'].label_from_instance = lambda s: f'{s.Tipo_servicio} — ${s.Precio_base:,.0f}'.replace(',', '.')


class AnularForm(forms.Form):
    motivo = forms.CharField(min_length=5, max_length=200, label='Motivo de la anulación',
                             widget=forms.Textarea(attrs={'rows': 3, 'class': 'form-control'}))


class RegistroClienteForm(forms.Form):
    dni = forms.CharField(label='DNI', widget=forms.TextInput(attrs={
        'inputmode': 'numeric', 'autocomplete': 'off', 'maxlength': '8', 'data-validar': 'dni', 'placeholder': 'Solo números, sin puntos'}))
    apellido = forms.CharField(max_length=50, label='Apellido', widget=forms.TextInput(attrs={
        'autocomplete': 'family-name', 'data-validar': 'persona', 'data-que': 'apellido'}))
    nombre = forms.CharField(max_length=50, label='Nombre', widget=forms.TextInput(attrs={
        'autocomplete': 'given-name', 'data-validar': 'persona', 'data-que': 'nombre'}))
    correo = forms.CharField(max_length=150, label='Correo', widget=forms.EmailInput(attrs={
        'autocomplete': 'email', 'data-validar': 'correo', 'placeholder': 'nombre@gmail.com'}))
    telefono = forms.CharField(max_length=20, label='Teléfono', widget=forms.TextInput(attrs={
        'type': 'tel', 'inputmode': 'tel', 'autocomplete': 'tel', 'data-validar': 'telefono',
        'placeholder': 'Con código de área, ej. 387 4112233'}))
    clave = forms.CharField(label='Clave', widget=forms.PasswordInput(attrs={
        'autocomplete': 'new-password', 'data-validar': 'clave-nueva'}),
                            help_text='8 o más caracteres, con mayúscula, minúscula, número y un caracter especial.')
    clave2 = forms.CharField(label='Repetir clave', widget=forms.PasswordInput(attrs={
        'autocomplete': 'new-password', 'data-validar': 'repetir', 'data-igual-a': 'id_clave'}))

    FALTA = {'dni': 'Escribí el DNI.', 'apellido': 'Escribí el apellido.', 'nombre': 'Escribí el nombre.',
             'correo': 'Escribí el correo.', 'telefono': 'Escribí el teléfono.', 'clave': 'Escribí una clave.',
             'clave2': 'Repetí la clave.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre, mensaje in self.FALTA.items():
            self.fields[nombre].error_messages['required'] = mensaje
        con_bootstrap(self)

    def clean_dni(self):
        dni = validaciones.para_form(validaciones.dni, self.cleaned_data['dni'])
        if Usuario.objects.filter(DNI=dni).exists():
            raise forms.ValidationError('Ya hay una cuenta con ese DNI.')
        return dni

    def clean_apellido(self):
        return validaciones.para_form(validaciones.persona, self.cleaned_data['apellido'], 'apellido')

    def clean_nombre(self):
        return validaciones.para_form(validaciones.persona, self.cleaned_data['nombre'], 'nombre')

    def clean_telefono(self):
        return validaciones.para_form(validaciones.telefono, self.cleaned_data['telefono'], obligatorio=True)

    def clean_correo(self):
        correo = validaciones.para_form(validaciones.correo, self.cleaned_data['correo'])
        if Usuario.objects.filter(Correo=correo).exists():
            raise forms.ValidationError('Ese correo ya está en uso.')
        return correo

    def clean_clave(self):
        valida, mensaje = validate_strong_password(self.cleaned_data['clave'])
        if not valida:
            raise forms.ValidationError(mensaje)
        return self.cleaned_data['clave']

    def clean(self):
        datos = super().clean()
        if datos.get('clave') and datos.get('clave2') and datos['clave'] != datos['clave2']:
            self.add_error('clave2', 'Las claves no coinciden.')
        return datos

    def datos_en_espera(self):
        """Lo que espera el código del correo (pedidos/verificacion.py): la clave ya va cifrada."""
        d = self.cleaned_data
        return {'dni': d['dni'], 'apellido': d['apellido'], 'nombre': d['nombre'], 'correo': d['correo'],
                'telefono': d['telefono'], 'clave_cifrada': hash_password(d['clave'])}

    def crear_cliente(self):
        return crear_cliente(self.datos_en_espera())


def crear_cliente(datos):
    """Da de alta al cliente con los datos ya revisados (y la clave ya cifrada)."""
    return Usuario.objects.create(
        DNI=datos['dni'], Apellido=datos['apellido'], Nombre=datos['nombre'], Correo=datos['correo'],
        Telefono=datos['telefono'] or None,
        NombreUsuario=nombre_usuario_libre(datos['apellido'], datos['nombre']),
        Clave=datos['clave_cifrada'], Activo=True,
        DebeCambiarClave=False,  # la clave la eligió el cliente
        idRol=Rol.objects.get(nom_rol='Cliente'))


PRECIO_MINIMO_PRINCIPAL, PRECIO_MAXIMO = 1000, 100000000


class CampoPesos(forms.DecimalField):
    """Un monto como lo escribe la gente: «185.000» o «$ 1.500» (los puntos son de miles). Se muestra igual,
    con el signo $ al lado (pedidos/_campo_pesos.html) y los puntos que pone pesos.js mientras se escribe."""
    widget = forms.TextInput

    def to_python(self, valor):
        if isinstance(valor, str):
            valor = valor.replace('$', '').replace(' ', '').replace('.', '').replace(',', '.')
        return super().to_python(valor)

    def prepare_value(self, valor):
        try:
            return f'{Decimal(valor):,.0f}'.replace(',', '.') if valor not in (None, '') else ''
        except (InvalidOperation, ValueError, TypeError):
            return valor

    def widget_attrs(self, widget):
        attrs = super().widget_attrs(widget)
        attrs.pop('step', None)
        attrs.update({'inputmode': 'numeric', 'autocomplete': 'off', 'data-pesos': '', 'placeholder': 'Ej.: 185.000'})
        return attrs


class ServicioForm(forms.ModelForm):
    """Los datos del servicio. Sus materiales van aparte: en la pantalla de Django con
    MaterialesServicioFormSet; en la API de React, con ServicioTextoForm."""

    class Meta:
        model = Servicio
        fields = ['Tipo_servicio', 'Categoria', 'Precio_base', 'Duracion_horas', 'Activo']
        field_classes = {'Precio_base': CampoPesos}
        labels = {'Tipo_servicio': 'Tipo de servicio', 'Precio_base': 'Precio base'}
        help_texts = {'Categoria': 'El cliente elige un principal por pedido y, si quiere, le suma adicionales. '
                                   'El principal se cobra con un recargo según el camión (Mediano +25 %, '
                                   'Grande +50 %); los adicionales, a su precio.',
                      'Duracion_horas': f'Cuánto ocupa el vehículo y el personal: de {reglas.MIN_HORAS} horas '
                                        f'a {reglas.MAX_HORAS} (5 días). Un día de trabajo son unas 10.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['Precio_base'].required = False  # en los adicionales puede quedar en 0
        self.fields['Duracion_horas'].widget.attrs.update(min=reglas.MIN_HORAS, max=reglas.MAX_HORAS)
        self.fields['Precio_base'].widget.attrs.pop('min', None)
        con_bootstrap(self)
        self.fields['Activo'].widget.attrs['class'] = 'form-check-input'

    def clean_Tipo_servicio(self):
        nombre = validaciones.para_form(validaciones.nombre_de_algo, self.cleaned_data['Tipo_servicio'],
                                        'nombre del servicio', minimo=3)
        clave = reglas.clave_objeto(nombre)  # «mudanza LOCAL» o «Mudanzas locales» son la misma «Mudanza local»
        repetido = next((s for s in Servicio.objects.exclude(pk=self.instance.pk)
                         if reglas.clave_objeto(s.Tipo_servicio) == clave), None)
        if repetido:
            raise forms.ValidationError(f'Ya existe el servicio «{repetido}».')
        return nombre[:1].upper() + nombre[1:]

    def clean(self):
        d = super().clean()
        if d.get('Categoria') == Servicio.ADICIONAL:
            d['Precio_base'] = d.get('Precio_base') or 0  # sin precio = gratis
            d['Duracion_horas'] = None  # no suman tiempo: la duración es la del principal
            self.errors.pop('Duracion_horas', None)
            if d['Precio_base'] < 0:
                self.add_error('Precio_base', 'El precio no puede ser negativo.')
            elif d['Precio_base'] > PRECIO_MAXIMO:
                self.add_error('Precio_base', 'El precio puede ser de hasta $100.000.000.')
        elif d.get('Categoria') == Servicio.PRINCIPAL:
            precio = d.get('Precio_base') or 0
            if not PRECIO_MINIMO_PRINCIPAL <= precio <= PRECIO_MAXIMO:
                self.add_error('Precio_base', 'El precio de una mudanza o un flete va de $1.000 a $100.000.000.')
            horas = d.get('Duracion_horas')
            if horas is None:
                self.add_error('Duracion_horas', 'Indicá cuántas horas dura el servicio.')
            elif not reglas.MIN_HORAS <= horas <= reglas.MAX_HORAS:
                self.add_error('Duracion_horas', f'La duración tiene que ser de {reglas.MIN_HORAS} '
                                                 f'a {reglas.MAX_HORAS} horas.')
        return d



class ServicioTextoForm(ServicioForm):
    """La versión de la API de React: los materiales llegan como texto «Mantas ×12, Film ×2»."""
    materiales = forms.CharField(required=False, label='Materiales que incluye',
                                 help_text='Separados por coma, con la cantidad por mudanza. Ej.: Mantas ×12, Film ×2')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields['materiales'].initial = materiales_texto(self.instance)

    def clean_materiales(self):
        return leer_materiales_texto(self.cleaned_data['materiales'])

    def save(self, commit=True):
        with transaction.atomic():
            servicio = super().save()
            guardar_materiales(servicio, self.cleaned_data['materiales'])
        return servicio


# ---- los materiales de un servicio: qué lleva y cuánto se sugiere por mudanza ----
class RecursoForm(forms.ModelForm):
    class Meta:
        model = RecursoAsignado
        fields = ['idMaterial', 'cant_sugerida']
        labels = {'idMaterial': 'Material', 'cant_sugerida': 'Cantidad por mudanza'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        activos = Material.objects.filter(Activo=True)
        if self.instance.pk:  # si el material se dio de baja, sigue apareciendo en el servicio que ya lo tenía
            activos = Material.objects.filter(Q(Activo=True) | Q(pk=self.instance.idMaterial_id))
        self.fields['idMaterial'].queryset = activos.order_by('nom_material')
        self.fields['idMaterial'].label_from_instance = lambda m: f'{m.nom_material} ({m.unidad_material})'
        self.fields['idMaterial'].empty_label = 'Elegí un material'
        self.fields['cant_sugerida'].widget.attrs.update(min=1, max=500)
        con_bootstrap(self)

    def clean_cant_sugerida(self):
        n = self.cleaned_data['cant_sugerida']
        if not 1 <= n <= 500:
            raise forms.ValidationError('De 1 a 500.')
        return n


class _BaseMateriales(forms.BaseInlineFormSet):
    def clean(self):
        # primero el aviso propio (más claro que el genérico de Django para valores repetidos)
        vistos = set()
        for f in self.forms:
            if not hasattr(f, 'cleaned_data') or f.cleaned_data.get('DELETE') or not f.cleaned_data.get('idMaterial'):
                continue
            m = f.cleaned_data['idMaterial']
            if m.pk in vistos:
                raise forms.ValidationError(f'{m.nom_material} está dos veces. Dejalo una sola vez con la cantidad total.')
            vistos.add(m.pk)
        super().clean()


MaterialesServicioFormSet = forms.inlineformset_factory(
    Servicio, RecursoAsignado, form=RecursoForm, formset=_BaseMateriales, extra=2, can_delete=True,
    max_num=12, validate_max=True)


def materiales_texto(servicio):
    """«Mantas acolchadas ×12, Film stretch ×2»: así los muestra y los recibe la API de React."""
    return ', '.join(f'{r.idMaterial.nom_material} ×{r.cant_sugerida}'
                     for r in servicio.recursos.select_related('idMaterial').order_by('idMaterial__nom_material'))


def _unico(qs):
    lista = list(qs[:2])
    return lista[0] if len(lista) == 1 else None


def leer_materiales_texto(texto):
    """Lee «Mantas ×12, film x2, Cinta de embalar» → [(material, cantidad)]. Cada nombre tiene que
    ser un material activo del catálogo (o el comienzo de uno solo); sin cantidad, es 1."""
    resultado, vistos = [], set()
    activos = Material.objects.filter(Activo=True)
    for parte in [p.strip() for p in (texto or '').split(',') if p.strip()]:
        m = re.match(r'^(.*?)\s*(?:[×xX*]\s*(\d+))?$', parte)
        nombre, cantidad = m.group(1).strip(), int(m.group(2) or 1)
        material = (_unico(activos.filter(nom_material__iexact=nombre))
                    or _unico(activos.filter(nom_material__istartswith=nombre))
                    or _unico(activos.filter(nom_material__icontains=nombre)))
        if material is None:
            raise forms.ValidationError(f'No hay un material «{nombre[:30]}» en el catálogo. Cargalo en Materiales.')
        if not 1 <= cantidad <= 500:
            raise forms.ValidationError(f'{material.nom_material}: la cantidad tiene que ser de 1 a 500.')
        if material.pk in vistos:
            raise forms.ValidationError(f'{material.nom_material} está repetido.')
        vistos.add(material.pk)
        resultado.append((material, cantidad))
    return resultado


def guardar_materiales(servicio, lista):
    with transaction.atomic():
        servicio.recursos.all().delete()  # los materiales se reemplazan; el servicio no se borra
        for material, cantidad in lista:
            RecursoAsignado.objects.create(idServicio=servicio, idMaterial=material, cant_sugerida=cantidad)


class MaterialForm(forms.ModelForm):
    """Alta y edición de un material. El stock no se edita acá: cambia con ingresos, salidas y
    ajustes (así queda registrado). Al crear uno se puede cargar el stock inicial."""
    stock_inicial = forms.IntegerField(required=False, min_value=0, max_value=100000, label='Stock inicial',
                                       help_text='Lo que hay hoy. Se registra como un ingreso.')

    class Meta:
        model = Material
        fields = ['nom_material', 'unidad_material', 'reutilizable', 'stock_min_material', 'Activo']
        labels = {'nom_material': 'Nombre', 'unidad_material': 'Unidad (unidades, rollos, kits…)',
                  'reutilizable': 'Es reutilizable (sale con la mudanza y vuelve)', 'stock_min_material': 'Stock mínimo',
                  'Activo': 'Activo (se puede usar en los servicios)'}
        help_texts = {'stock_min_material': 'Si el stock baja de este número, el administrador recibe un aviso.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields['stock_inicial']
        self.fields['stock_min_material'].widget.attrs.update(min=0, max=100000)
        con_bootstrap(self)
        for campo in ('reutilizable', 'Activo'):
            self.fields[campo].widget.attrs['class'] = 'form-check-input'

    def clean_stock_min_material(self):
        n = self.cleaned_data.get('stock_min_material')
        if n is not None and not 0 <= n <= 100000:
            raise forms.ValidationError('El stock mínimo va de 0 a 100.000.')
        return n

    def clean_nom_material(self):
        nombre = validaciones.para_form(validaciones.nombre_de_algo, self.cleaned_data['nom_material'],
                                        'nombre del material', maximo=60)
        if Material.objects.filter(nom_material__iexact=nombre).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Ya hay un material con ese nombre.')
        return nombre[:1].upper() + nombre[1:]

    def clean_unidad_material(self):
        unidad = ' '.join(self.cleaned_data['unidad_material'].split()).lower()
        if not unidad:
            return 'unidades'
        return validaciones.para_form(validaciones.nombre_de_algo, unidad, 'la unidad', maximo=20)


class MovimientoMaterialForm(forms.Form):
    """Lo que carga el administrador a mano: una compra (ingreso) o un ajuste del inventario."""
    tipo = forms.ChoiceField(label='Tipo', choices=[('Ingreso', 'Ingreso (compra o reposición)'),
                                                     ('Ajuste', 'Ajuste del inventario (después de contar)')])
    cantidad = forms.IntegerField(label='Cantidad', min_value=-100000, max_value=100000,
                                  help_text='En un ajuste: positiva si hay más de lo que dice el sistema, '
                                            'negativa si hay menos.')
    observacion = forms.CharField(label='Observación', max_length=200, required=False,
                                  help_text='En un ajuste es obligatoria: contá el motivo.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        con_bootstrap(self)


class ObjetoForm(forms.ModelForm):
    class Meta:
        model = Objeto
        fields = ['nom_objeto', 'Activo']
        labels = {'nom_objeto': 'Nombre del objeto'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        con_bootstrap(self)
        self.fields['nom_objeto'].widget.attrs['placeholder'] = 'Ej.: Piano'
        self.fields['Activo'].widget.attrs['class'] = 'form-check-input'

    def clean_nom_objeto(self):
        nombre = validaciones.para_form(validaciones.nombre_de_algo, self.cleaned_data['nom_objeto'],
                                        'nombre del objeto', maximo=100)
        nombre = nombre[:1].upper() + nombre[1:]
        if nombre.lower() == Objeto.OTRO.lower():
            raise forms.ValidationError('«Otro» ya existe y es fijo.')
        clave = reglas.clave_objeto(nombre)
        otros = [o for o in Objeto.objects.exclude(pk=self.instance.pk) if not o.es_otro]
        repetido = next((o for o in otros if reglas.clave_objeto(o.nom_objeto) == clave), None)
        if repetido:
            raise forms.ValidationError(f'Ya existe «{repetido}» en la lista.')
        parecido = reglas.parecido_del_catalogo(nombre, otros)
        if parecido:  # «Eladera» cuando ya está «Heladera»: la lista no se llena de variantes
            raise forms.ValidationError(f'Se parece a «{parecido}», que ya está en la lista. Si es otra cosa, '
                                        'escribilo de otra forma.')
        return nombre


class PersonaField(forms.ModelChoiceField):
    def label_from_instance(self, u):
        return f'{u.Apellido}, {u.Nombre}'


class PersonasField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, u):
        return f'{u.Apellido}, {u.Nombre}'


class AsignarPersonalForm(forms.Form):
    """Solo ofrece al personal libre en el horario del pedido; las reglas se vuelven a controlar en reglas.py."""
    chofer = PersonaField(queryset=Usuario.objects.none(), label='Chofer', empty_label='Elegí el chofer')
    ayudantes = PersonasField(queryset=Usuario.objects.none(), required=False, label='Ayudantes de carga',
                              widget=forms.CheckboxSelectMultiple)

    def __init__(self, *args, pedido, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['chofer'].queryset = reglas.personal_libre(pedido, reglas.ROL_CHOFER)
        # los ayudantes que pueden hacer alguna de las tareas; cada uno con su tarea (solo las que puede hacer)
        self.libres = reglas.ayudantes_libres(pedido)
        self.fields['ayudantes'].queryset = Usuario.objects.filter(pk__in=[a.pk for a in self.libres]) \
                                                           .order_by('Apellido', 'Nombre')
        inicio = timezone.localtime(pedido.inicio)
        nombres = dict(PersonalPedido.TAREAS)

        def horario(tarea):
            desde, hasta = (timezone.localtime(x) for x in reglas.ventana(pedido.inicio, pedido.duracion_horas, tarea))
            return ' a '.join(f'{x:%H:%M}' if x.date() == inicio.date() else f'{x:%d/%m %H:%M}' for x in (desde, hasta))

        actuales = self.initial.get('tareas') or {}
        for a in self.libres:
            self.fields[f'tarea_{a.pk}'] = forms.ChoiceField(
                choices=[(t, f'{nombres[t]} ({horario(t)})') for t in a.tareas_libres], required=False,
                initial=actuales.get(a.pk) if actuales.get(a.pk) in a.tareas_libres else a.tareas_libres[0],
                label=f'Tarea de {a.Nombre} {a.Apellido}')
        con_bootstrap(self)

    def filas_ayudantes(self):
        """Para la pantalla: cada ayudante con su casilla y su tarea."""
        casillas = {str(op.data['value']): op for op in self['ayudantes']}
        nombres = dict(PersonalPedido.TAREAS)
        return [{'persona': a, 'casilla': casillas[str(a.pk)], 'tarea': self[f'tarea_{a.pk}'],
                 'solo': ' o '.join(f'«{nombres[t]}»' for t in a.tareas_libres) if len(a.tareas_libres) < len(reglas.TAREAS) else ''}
                for a in self.libres if str(a.pk) in casillas]

    def tareas(self):
        """{id del ayudante: tarea} de los ayudantes elegidos."""
        return {a.pk: self.cleaned_data.get(f'tarea_{a.pk}') or PersonalPedido.COMPLETA
                for a in self.cleaned_data.get('ayudantes', [])}
