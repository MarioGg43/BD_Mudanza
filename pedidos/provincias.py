"""En qué provincia queda cada dirección, para saber si la mudanza es dentro de Salta o a otra provincia.

En «Pedir una mudanza» la persona elige la provincia y la localidad de una lista y escribe la calle
aparte; con eso se arma un solo texto, el que se guarda en el pedido: «Belgrano 100, El Carril, Salta»
(componer). Como la provincia va siempre al final, después se lee sin adivinar (provincia_de).

Para las direcciones escritas de corrido (los pedidos viejos o la app) se usa el mismo criterio que la
búsqueda del mapa (mapa.geocodificar): es de Salta salvo que después de la coma diga otra provincia o
una ciudad de otra provincia («Mitre 50, Córdoba»). Se mira solo lo que va después de la coma porque
antes van las calles, y hay calles que se llaman como provincias («Mendoza 300, Salta», «Av. Jujuy 50»)."""
import json
import re
import unicodedata
from pathlib import Path

SALTA = 'Salta'

# provincia → nombres con los que se la puede escribir, más sus ciudades principales.
# La Ciudad de Buenos Aires va antes que la provincia: si no, «ciudad de buenos aires» sería la provincia.
OTRAS = {
    'Ciudad de Buenos Aires': ['ciudad de buenos aires', 'ciudad autonoma de buenos aires', 'caba',
                               'capital federal'],
    'Buenos Aires': ['buenos aires', 'la plata', 'mar del plata', 'bahia blanca', 'tandil', 'quilmes', 'lanus',
                     'moron', 'san isidro', 'tigre', 'pilar', 'lomas de zamora'],
    'Catamarca': ['catamarca', 'san fernando del valle'],
    'Chaco': ['chaco', 'resistencia', 'saenz pena'],
    'Chubut': ['chubut', 'rawson', 'comodoro rivadavia', 'trelew', 'puerto madryn'],
    'Córdoba': ['cordoba', 'villa carlos paz', 'rio cuarto', 'villa maria'],
    'Corrientes': ['corrientes', 'goya'],
    'Entre Ríos': ['entre rios', 'parana', 'concordia', 'gualeguaychu'],
    'Formosa': ['formosa', 'clorinda'],
    'Jujuy': ['jujuy', 'san salvador de jujuy', 'palpala', 'perico', 'libertador general san martin',
              'humahuaca', 'tilcara', 'la quiaca'],
    'La Pampa': ['la pampa', 'santa rosa'],
    'La Rioja': ['la rioja', 'chilecito'],
    'Mendoza': ['mendoza', 'san rafael', 'godoy cruz'],
    'Misiones': ['misiones', 'posadas', 'obera', 'puerto iguazu'],
    'Neuquén': ['neuquen', 'san martin de los andes'],
    'Río Negro': ['rio negro', 'viedma', 'bariloche', 'general roca', 'cipolletti'],
    'San Juan': ['san juan'],
    'San Luis': ['san luis', 'villa mercedes'],
    'Santa Cruz': ['santa cruz', 'rio gallegos', 'caleta olivia'],
    'Santa Fe': ['santa fe', 'rosario', 'rafaela', 'venado tuerto'],
    'Santiago del Estero': ['santiago del estero', 'la banda', 'termas de rio hondo'],
    'Tierra del Fuego': ['tierra del fuego', 'ushuaia', 'rio grande'],
    'Tucumán': ['tucuman', 'san miguel de tucuman', 'tafi viejo', 'yerba buena'],
}
# lugares de Salta que contienen el nombre de otro lugar («Rosario de Lerma» no es Rosario, Santa Fe)
DE_SALTA = ['rosario de lerma', 'rosario de la frontera', 'general guemes', 'san lorenzo', 'la merced',
            'santa rosa de tastil', 'colonia santa rosa', 'el carril']

# las localidades de Salta que se sugieren al escribir (se puede escribir otra)
LOCALIDADES_SALTA = [
    'Salta', 'Aguaray', 'Aguas Blancas', 'Angastaco', 'Animaná', 'Apolinario Saravia', 'Atocha', 'Cachi',
    'Cafayate', 'Campo Quijano', 'Campo Santo', 'Cerrillos', 'Chicoana', 'Colonia Santa Rosa',
    'Coronel Moldes', 'El Bordo', 'El Carril', 'El Galpón', 'El Jardín', 'El Potrero', 'El Quebrachal',
    'El Tala', 'Embarcación', 'General Ballivián', 'General Güemes', 'General Mosconi', 'General Pizarro',
    'Guachipas', 'Hipólito Yrigoyen', 'Iruya', 'Isla de Cañas', 'Joaquín V. González', 'La Caldera',
    'La Candelaria', 'La Merced', 'La Poma', 'La Silleta', 'La Viña', 'Las Lajitas', 'Los Toldos', 'Metán',
    'Molinos', 'Nazareno', 'Orán', 'Payogasta', 'Pichanal', 'Río Piedras', 'Rivadavia',
    'Rosario de la Frontera', 'Rosario de Lerma', 'Salvador Mazza', 'San Antonio de los Cobres', 'San Carlos',
    'San Lorenzo', 'Santa Victoria Este', 'Santa Victoria Oeste', 'Seclantás', 'Tartagal', 'Tolar Grande',
    'Urundel', 'Vaqueros',
]


def _normal(texto):
    t = unicodedata.normalize('NFD', (texto or '').lower())
    return ' '.join(re.sub(r'[^a-z0-9 ]', ' ', ''.join(c for c in t if unicodedata.category(c) != 'Mn')).split())


# la lista para elegir: Salta primero y después las demás en orden alfabético
PROVINCIAS = [SALTA] + sorted(OTRAS, key=_normal)
# el nombre exacto de cada provincia (sin tildes ni mayúsculas) → cómo se escribe
_EXACTA = {_normal(p): p for p in PROVINCIAS}
_EXACTA.update({'caba': 'Ciudad de Buenos Aires', 'capital federal': 'Ciudad de Buenos Aires',
                'ciudad autonoma de buenos aires': 'Ciudad de Buenos Aires',
                'provincia de buenos aires': 'Buenos Aires', 'provincia de salta': SALTA})
_LOCALIDAD = {_normal(x): x for x in LOCALIDADES_SALTA}


def provincia_exacta(nombre):
    """La provincia de la lista que corresponde a ese nombre («cordoba» → «Córdoba»), o ''."""
    return _EXACTA.get(_normal(nombre), '')


def localidad_prolija(localidad, provincia):
    """Si es una localidad de Salta de la lista, escrita como en la lista («el carril» → «El Carril»)."""
    texto = ' '.join((localidad or '').split())
    return _LOCALIDAD.get(_normal(texto), texto) if provincia == SALTA else texto


# el listado oficial de localidades (Georef, datos.gob.ar), el mismo que se sugiere en el pedido.
# Lo arma documentacion/herramientas/localidades_georef.py.
LISTADO_OFICIAL = Path(__file__).resolve().parent.parent / 'usuarios' / 'static' / 'datos' / 'localidades_ar.json'
_oficiales = None


def es_localidad_oficial(localidad, provincia):
    """Si es una localidad de esa provincia según el listado oficial. Sirve para no rechazar nombres reales
    que parecen escritos al azar: «Armstrong» (Santa Fe), «Riacho He-He» (Formosa), «El 49» (Santiago)."""
    global _oficiales
    if _oficiales is None:
        try:
            datos = json.loads(LISTADO_OFICIAL.read_text(encoding='utf-8'))['localidades']
        except (OSError, ValueError, KeyError):
            datos = {}
        _oficiales = {p: {_normal(n) for n in nombres} for p, nombres in datos.items()}
    return bool(localidad) and _normal(localidad) in _oficiales.get(provincia, set())


def para_revisar(direccion):
    """La dirección sin la localidad si es una del listado oficial, para revisar que tenga sentido solo lo
    que escribió la persona (la calle)."""
    calle, localidad, provincia = partes(direccion)
    if ',' in (direccion or '') and es_localidad_oficial(localidad, provincia):
        return ', '.join(x for x in (calle, provincia) if x)
    return direccion


def componer(calle, localidad, provincia):
    """El texto que se guarda: «Belgrano 100, El Carril, Salta». Si la localidad se llama como la
    provincia (la capital: «Salta», «Córdoba») va una sola vez: «Belgrano 1250, Salta»."""
    partes = [' '.join((calle or '').split()), ' '.join((localidad or '').split())]
    if _normal(localidad) != _normal(provincia):
        partes.append(provincia)
    return ', '.join(p for p in partes if p)


def partes(direccion):
    """Al revés que componer, para modificar un pedido: (calle, localidad, provincia).
    «Los Ceibos 340, Cerrillos» → ('Los Ceibos 340', 'Cerrillos', 'Salta'); sin coma, la capital."""
    trozos = [t.strip() for t in (direccion or '').split(',') if t.strip()]
    if len(trozos) < 2:
        return (trozos[0] if trozos else '', SALTA, SALTA)
    provincia = provincia_exacta(trozos[-1])
    if provincia and len(trozos) >= 3:
        return ', '.join(trozos[:-2]), trozos[-2], provincia
    if provincia:                                         # «Mitre 50, Córdoba»: la capital de esa provincia
        return trozos[0], trozos[-1], provincia
    return ', '.join(trozos[:-1]), trozos[-1], provincia_de(direccion)


def provincia_de(direccion):
    """'Salta' o el nombre de la otra provincia que dice la dirección."""
    if ',' not in (direccion or ''):
        return SALTA
    exacta = provincia_exacta(direccion.rsplit(',', 1)[1])   # lo que arma componer: la provincia al final
    if exacta:
        return exacta
    lugar = _normal(direccion.split(',', 1)[1])
    if re.search(r'\bsalta\b', lugar):
        return SALTA
    for nombre in DE_SALTA:
        lugar = lugar.replace(nombre, ' ')
    for provincia, nombres in OTRAS.items():
        if any(re.search(rf'\b{re.escape(n)}\b', lugar) for n in nombres):
            return provincia
    return SALTA


def es_nacional(servicio):
    """Si el servicio es una mudanza a otra provincia («Mudanza nacional»)."""
    nombre = _normal(getattr(servicio, 'Tipo_servicio', servicio))
    return any(p in nombre for p in ('nacional', 'interprovincial', 'larga distancia'))


def error_de_destino(servicio, origen, destino):
    """El mensaje si el servicio no corresponde a las direcciones, o '' si está bien.
    Dentro de Salta: «Flete urbano» o «Mudanza local». De una provincia a otra (cualquiera): «Mudanza
    nacional». Dentro de otra provincia (de Córdoba a Córdoba) la empresa no trabaja."""
    desde, hasta = provincia_de(origen), provincia_de(destino)
    if desde == hasta and desde != SALTA:
        return (f'Las dos direcciones quedan en {desde}. La empresa hace mudanzas dentro de Salta '
                'o de una provincia a otra.')
    if es_nacional(servicio):
        if desde == hasta:
            return (f'«{servicio}» es para mudarte a otra provincia, y las dos direcciones quedan en Salta. '
                    'Elegí «Mudanza local» o «Flete urbano», o cambiá la provincia de destino.')
        return ''
    if desde != SALTA or hasta != SALTA:
        otra = hasta if hasta != SALTA else desde
        return f'«{servicio}» es dentro de Salta, y una de las direcciones queda en {otra}. Para eso elegí «Mudanza nacional».'
    return ''
