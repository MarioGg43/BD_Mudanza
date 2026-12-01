from django import forms
from django.utils import timezone

from pedidos.reglas import tiene_pedidos_activos
from usuarios import validaciones
from usuarios.models import Usuario, Vehiculo


class VehiculoForm(forms.ModelForm):
    class Meta:
        model = Vehiculo
        fields = [
            'patente', 'marca_modelo', 'tipo_vehiculo',
            'capacidad_kg', 'capacidad_m3', 'estado',
            'kilometraje', 'anio', 'chofer_asignado', 'observaciones',
        ]
        labels = {
            'patente': 'Patente',
            'marca_modelo': 'Marca y modelo',
            'tipo_vehiculo': 'Tipo de vehículo',
            'capacidad_kg': 'Carga máxima (kg)',
            'capacidad_m3': 'Volumen máximo (m³)',
            'estado': 'Estado',
            'kilometraje': 'Kilometraje',
            'anio': 'Año',
            'chofer_asignado': 'Chofer habitual',
            'observaciones': 'Observaciones',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # La patente es la clave primaria: si se cambiara al editar, Django
        # insertaría un vehículo nuevo en vez de modificar el existente.
        if self.instance.pk:
            self.fields['patente'].disabled = True
        # Solo se puede asignar un chofer activo
        self.fields['chofer_asignado'].queryset = Usuario.objects.filter(
            idRol__nom_rol='Chofer', Activo=True).order_by('Apellido', 'Nombre')
        # Asignación automática de clases CSS de Bootstrap según el tipo de widget
        for field_name, field in self.fields.items():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs.update({'class': 'form-select'})
            elif isinstance(field.widget, forms.Textarea):
                field.widget.attrs.update({'class': 'form-control', 'rows': 3})
            else:
                field.widget.attrs.update({'class': 'form-control'})
        # los mismos rangos que se controlan al guardar, para que se avisen mientras se escribe (validar.js)
        for campo, (minimo, maximo, _) in self.RANGOS.items():
            self.fields[campo].widget.attrs.update({'min': minimo, 'max': maximo})
        self.fields['anio'].widget.attrs.update({'min': 1980, 'max': timezone.localdate().year + 1, 'step': 1})
        self.fields['patente'].widget.attrs.update({'data-validar': 'patente', 'placeholder': 'AB123CD o ABC123'})
        self.fields['marca_modelo'].widget.attrs.update({'data-validar': 'nombre-cosa', 'data-min-letras': 3})

    # Lo que carga y lo que entra en cada tamaño de camión (con margen: la flota de la empresa entra holgada)
    TAMANOS = {
        Vehiculo.CHICO: ((100, 2000), (1, 15)),
        Vehiculo.MEDIANO: ((1500, 5000), (10, 30)),
        Vehiculo.GRANDE: ((3500, 40000), (20, 100)),
    }

    def clean(self):
        datos = super().clean()
        tipo, kg, m3 = datos.get('tipo_vehiculo'), datos.get('capacidad_kg'), datos.get('capacidad_m3')
        if tipo in self.TAMANOS:
            (kg_min, kg_max), (m3_min, m3_max) = self.TAMANOS[tipo]
            if kg is not None and not kg_min <= kg <= kg_max:
                self.add_error('capacidad_kg', f'Un «{tipo}» carga de {kg_min:,} a {kg_max:,} kg. Revisá la carga o '
                                               'elegí otro tipo de vehículo.'.replace(',', '.'))
            if m3 is not None and not m3_min <= m3 <= m3_max:
                self.add_error('capacidad_m3', f'En un «{tipo}» entran de {m3_min} a {m3_max} m³. Revisá el volumen '
                                               'o elegí otro tipo de vehículo.')
        km = datos.get('kilometraje')
        if self.instance.pk and km is not None and self.instance.kilometraje and km < self.instance.kilometraje:
            self.add_error('kilometraje', f'El kilometraje no puede bajar: el vehículo tenía '
                                          f'{self.instance.kilometraje:,.0f} km.'.replace(',', '.'))
        if (self.instance.pk and datos.get('estado') and datos['estado'] != 'Disponible'
                and tiene_pedidos_activos(patente_vehiculo=self.instance.pk)):
            self.add_error('estado', 'Tiene pedidos pendientes o confirmados: no puede dejar de estar disponible.')
        return datos

    # Rangos razonables para un vehículo de mudanzas: frenan errores de tipeo (un cero de más)
    RANGOS = {
        'capacidad_kg': (100, 40000, 'La capacidad va de 100 a 40.000 kg.'),
        'capacidad_m3': (1, 100, 'El volumen va de 1 a 100 m³.'),
        'kilometraje': (0, 2000000, 'El kilometraje va de 0 a 2.000.000 km.'),
    }

    def _en_rango(self, campo):
        valor = self.cleaned_data.get(campo)
        minimo, maximo, mensaje = self.RANGOS[campo]
        if valor is not None and not minimo <= valor <= maximo:
            raise forms.ValidationError(mensaje)
        return valor

    def clean_capacidad_kg(self):
        return self._en_rango('capacidad_kg')

    def clean_capacidad_m3(self):
        return self._en_rango('capacidad_m3')

    def clean_kilometraje(self):
        return self._en_rango('kilometraje')

    def clean_anio(self):
        anio = self.cleaned_data.get('anio')
        if anio is not None and not 1980 <= anio <= timezone.localdate().year + 1:
            raise forms.ValidationError(f'El año va de 1980 a {timezone.localdate().year + 1}.')
        return anio

    def clean_patente(self):
        # Se guarda siempre en mayúsculas y sin espacios, como en el Hito 2
        patente = validaciones.para_form(validaciones.patente, self.cleaned_data['patente'])
        if not self.instance.pk:
            # AE123CD y AE-123-CD son la misma patente
            sin_guiones = patente.replace('-', '')
            if any(p.replace('-', '') == sin_guiones for p in Vehiculo.objects.values_list('patente', flat=True)):
                raise forms.ValidationError('Ya hay un vehículo con esa patente.')
        return patente

    def clean_observaciones(self):
        texto = ' '.join((self.cleaned_data.get('observaciones') or '').split())
        if texto:
            texto = validaciones.para_form(validaciones.texto_con_sentido, texto, 'las observaciones')
        return texto or None

    def clean_marca_modelo(self):
        return validaciones.para_form(validaciones.nombre_de_algo, self.cleaned_data['marca_modelo'],
                                      'marca y modelo', minimo=3)
