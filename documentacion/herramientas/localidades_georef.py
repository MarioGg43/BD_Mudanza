"""Arma el listado de localidades de cada provincia que se sugiere en «Pedir una mudanza».

Fuente: la API Georef del Estado nacional (datos.gob.ar), que publica las localidades del país (BAHRA).
Se guarda como un archivo dentro del sistema (usuarios/static/datos/localidades_ar.json), así el formulario
no depende de que la API esté en línea. A las de Salta se les suman las de pedidos/provincias.py, que son las
que la empresa ya sugería; esas mismas se muestran primero («destacadas») antes de que la persona escriba.

Uso (desde la carpeta del proyecto): python documentacion/herramientas/localidades_georef.py
"""
import json
import os
import sys
import unicodedata
import urllib.request

RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, RAIZ)
from pedidos.provincias import LOCALIDADES_SALTA, PROVINCIAS  # noqa: E402

URL = 'https://apis.datos.gob.ar/georef/api/localidades?max=5000&campos=nombre,provincia.nombre&aplanar=true'
SALIDA = os.path.join(RAIZ, 'usuarios', 'static', 'datos', 'localidades_ar.json')
# los dos nombres que la Georef escribe distinto que la lista del pedido
NOMBRE = {'Ciudad Autónoma de Buenos Aires': 'Ciudad de Buenos Aires',
          'Tierra del Fuego, Antártida e Islas del Atlántico Sur': 'Tierra del Fuego'}


def sin_tildes(texto):
    return ''.join(c for c in unicodedata.normalize('NFD', texto.lower()) if unicodedata.category(c) != 'Mn')


def main():
    with urllib.request.urlopen(URL, timeout=60) as r:
        datos = json.load(r)
    assert datos['cantidad'] == datos['total'], 'La Georef devolvió menos localidades que el total: pedir por partes.'
    por_provincia = {p: {} for p in PROVINCIAS}
    for loc in datos['localidades']:
        provincia = NOMBRE.get(loc['provincia_nombre'], loc['provincia_nombre'])
        nombre = ' '.join(unicodedata.normalize('NFC', loc['nombre']).split())
        if provincia not in por_provincia:
            raise SystemExit(f'Provincia desconocida: {provincia}')
        por_provincia[provincia].setdefault(sin_tildes(nombre), nombre)  # la misma localidad en dos departamentos: una vez
    for nombre in LOCALIDADES_SALTA:
        por_provincia['Salta'].setdefault(sin_tildes(nombre), nombre)
    resultado = {p: sorted(nombres.values(), key=sin_tildes) for p, nombres in por_provincia.items()}
    os.makedirs(os.path.dirname(SALIDA), exist_ok=True)
    with open(SALIDA, 'w', encoding='utf-8') as f:
        json.dump({'localidades': resultado, 'destacadas': {'Salta': LOCALIDADES_SALTA}}, f,
                  ensure_ascii=False, separators=(',', ':'))
    print('ok', SALIDA, os.path.getsize(SALIDA), 'bytes')
    for p, nombres in resultado.items():
        print(f'  {p:24} {len(nombres)}')


main()
