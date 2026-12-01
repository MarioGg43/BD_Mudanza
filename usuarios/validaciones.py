"""Reglas de los datos que escribe la gente (DNI, nombres, teléfono, correo, textos).
Las usan los formularios de Django, las operaciones de usuarios y la API de React, así la
regla se escribe una sola vez. En el navegador, validar.js hace lo mismo mientras se escribe;
esto es la segunda barrera, por si alguien se lo saltea."""
import re
import unicodedata

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

LETRA = 'A-Za-zÁÉÍÓÚÜÑáéíóúüñ'
PERSONA = re.compile(rf"^[{LETRA}]+(?:[ '\-][{LETRA}]+)*$")
PATENTE = re.compile(r'^(?:[A-Z]{2}-?\d{3}-?[A-Z]{2}|[A-Z]{3}-?\d{3})$')
MINUSCULAS = {'de', 'del', 'la', 'las', 'los', 'y'}


# Palabras que no corresponden en el sistema de una empresa. Se comparan enteras, sin tildes ni mayúsculas,
# sin letras estiradas («puuuto») y con los números que se usan para disimularlas («put0»). Enteras para no
# frenar palabras de verdad que las contienen: «computadora», «vehículo», «ortopedia».
GROSERIAS = {
    'puto', 'puta', 'putos', 'putas', 'putita', 'putito', 'mierda', 'mierdas', 'mierdoso', 'boludo', 'boluda',
    'boludos', 'boludas', 'boludez', 'pelotudo', 'pelotuda', 'pelotudos', 'pelotudas', 'pelotudez', 'conchudo',
    'conchuda', 'conchudos', 'carajo', 'chota', 'chotas', 'choto', 'verga', 'vergas', 'pija', 'pijas', 'culo',
    'culos', 'orto', 'ortos', 'hdp', 'lpm', 'ctm', 'trolo', 'trola', 'trolos', 'mogolico', 'mogolica', 'idiota',
    'idiotas', 'imbecil', 'imbeciles', 'estupido', 'estupida', 'estupidos', 'garcha', 'poronga', 'culiado',
    'culiao', 'pajero', 'pajera', 'cagada', 'fuck', 'shit', 'bitch',
}
FRASES_GROSERAS = ('hijo de puta', 'hija de puta', 'la concha de')
# filas del teclado escritas de corrido: «asdf», «qwer»… (sin las que aparecen en palabras reales)
TECLADO = ('qwer', 'asdf', 'sdfg', 'dfgh', 'fghj', 'ghjk', 'hjkl', 'zxcv', 'xcvb', 'cvbn', 'vbnm', 'tyui', 'yuio',
           'uiop', 'asdasd')
DISFRAZ = str.maketrans({'0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '@': 'a', '$': 's'})


def _normal(texto):
    t = unicodedata.normalize('NFKD', texto or '').encode('ascii', 'ignore').decode().lower()
    return t


def sin_sentido(texto):
    """'grosero' si tiene malas palabras; 'en_broma' si parece risa o teclas al azar («jajaja», «jjjj»,
    «asdf», «xdxd»); None si está bien."""
    t = _normal(texto)
    palabras = []
    for p in re.findall(r'[a-z0-9@$]+', t):
        if re.search('[a-z]', p):
            palabras.append(p.translate(DISFRAZ))
    estirada = lambda p: re.sub(r'(.)\1+', r'\1', p)  # «puuuuto» → «puto»
    if any(estirada(p) in {estirada(g) for g in GROSERIAS} for p in palabras):
        return 'grosero'
    seguido = ' '.join(estirada(p) for p in palabras)
    if any(f in seguido for f in FRASES_GROSERAS):
        return 'grosero'
    junto = ''.join(palabras)
    if any(k in junto for k in TECLADO):
        return 'en_broma'
    # risa: «jajaja», «jeje je», «ahahah»; o un pedazo de 2 o 3 letras repetido 3 veces («asdasdasd»)
    if re.search(r'(?:j[aeiou]|h[aeiou]|[aeiou]j|[aeiou]h){3,}', junto):
        return 'en_broma'
    for p in palabras:
        letras_p = re.sub('[^a-z]', '', p)
        if re.search(r'([a-z]{2,3})\1{2,}', letras_p):
            return 'en_broma'
        if re.search(r'[bcdfghjklmnpqrstvwxz]{5,}', letras_p):      # cinco consonantes seguidas: «sdfgh»
            return 'en_broma'
        if len(letras_p) >= 4 and not re.search('[aeiouy]', letras_p):  # sin vocales: «xdxd», «pfff»
            return 'en_broma'
    return None


def mensaje_sin_sentido(texto, que):
    """El aviso para la persona, o '' si el texto está bien. `que` va con el artículo: «el nombre»."""
    tipo = sin_sentido(texto)
    if tipo == 'grosero':
        return f'Revisá {que}: tiene palabras que no corresponden.'
    if tipo:
        return f'Revisá {que}: no parece escrito en serio.'
    return ''


class DatoInvalido(ValueError):
    """Un dato mal escrito, con el mensaje para la persona."""


def letras(texto):
    return sum(c.isalpha() for c in texto or '')


def repite_letras(texto, veces=3):
    """True si tiene la misma letra veces o más seguidas («aaaa»): no es un nombre ni un texto."""
    return re.search(rf'([{LETRA}])\1{{{veces - 1},}}', texto or '', re.IGNORECASE) is not None


def dni(valor):
    """7 u 8 números, sin puntos. Devuelve el número."""
    texto = str(valor if valor is not None else '').strip()
    if not texto:
        raise DatoInvalido('Escribí el DNI.')
    if not texto.isdigit():
        raise DatoInvalido('El DNI lleva solo números, sin puntos ni espacios.')
    if not 7 <= len(texto.lstrip('0')) <= 8:
        raise DatoInvalido('El DNI tiene 7 u 8 números.')
    numeros = texto.lstrip('0')
    if len(set(numeros)) == 1 or numeros in '1234567890' or numeros in '9876543210':
        raise DatoInvalido('Revisá el DNI: no parece un DNI real.')
    return int(texto)


def persona(valor, que='nombre'):
    """Nombre o apellido: letras (con tildes), y entre palabras un espacio, un apóstrofo o un
    guion. De 2 a 50 caracteres. Devuelve el texto prolijo: «maría  de la paz» → «María de la Paz»."""
    texto = ' '.join((valor or '').split())
    if not texto:
        raise DatoInvalido(f'Escribí el {que}.')
    if not PERSONA.match(texto):
        raise DatoInvalido(f'El {que} lleva solo letras (puede tener espacios, apóstrofo o guion).')
    if letras(texto) < 2:
        raise DatoInvalido(f'El {que} tiene que tener al menos 2 letras.')
    if len(texto) > 50:
        raise DatoInvalido(f'El {que} puede tener hasta 50 caracteres.')
    if repite_letras(texto) or not re.search('[aeiouáéíóúü]', texto, re.IGNORECASE) or sin_sentido(texto):
        raise DatoInvalido(mensaje_sin_sentido(texto, f'el {que}') or f'Revisá el {que}: no parece un {que} real.')
    palabras = texto.split(' ')
    return ' '.join(p.lower() if i and p.lower() in MINUSCULAS else _capitalizar(p) for i, p in enumerate(palabras))


def _capitalizar(palabra):
    # «o'brien» → «O'Brien», «pérez-gómez» → «Pérez-Gómez»
    return re.sub(rf"(^|['\-])([{LETRA}])", lambda m: m.group(1) + m.group(2).upper(), palabra.lower())


def telefono(valor, obligatorio=False):
    """Con código de área: de 10 a 13 números (387 4112233, +54 9 387 4112233). Se aceptan
    espacios, guiones y un + al principio. Vacío → None, salvo que sea obligatorio."""
    texto = ' '.join((valor or '').split())
    if not texto:
        if obligatorio:
            raise DatoInvalido('Escribí el teléfono.')
        return None
    if not re.match(r'^\+?[\d -]+$', texto):
        raise DatoInvalido('El teléfono lleva solo números, espacios o guiones (y un + al principio).')
    digitos = sum(c.isdigit() for c in texto)
    if not 10 <= digitos <= 13:
        raise DatoInvalido('Escribí el teléfono con código de área: 10 números, por ejemplo 387 4112233.')
    return texto


def correo(valor):
    texto = (valor or '').strip().lower()
    if not texto:
        raise DatoInvalido('Escribí el correo.')
    try:
        validate_email(texto)
    except ValidationError:
        raise DatoInvalido('Escribí un correo válido, por ejemplo nombre@gmail.com.')
    if len(texto) > 150:
        raise DatoInvalido('El correo puede tener hasta 150 caracteres.')
    return texto


def nombre_de_algo(valor, que='nombre', minimo=2, maximo=100):
    """El nombre de un servicio, un objeto, un material, un rol o un modelo de vehículo: puede
    llevar números («Camión 3/4»), pero tiene que tener letras y no ser una letra repetida."""
    texto = ' '.join((valor or '').split())
    if not texto:
        raise DatoInvalido(f'Escribí el {que}.')
    if letras(texto) < minimo:
        raise DatoInvalido(f'El {que} tiene que tener al menos {minimo} letras.')
    if len(texto) > maximo:
        raise DatoInvalido(f'El {que} puede tener hasta {maximo} caracteres.')
    if repite_letras(texto, 4):
        raise DatoInvalido(f'Revisá el {que}: tiene una letra repetida muchas veces.')
    if sin_sentido(texto):
        raise DatoInvalido(mensaje_sin_sentido(texto, f'el {que}'))
    return texto


def texto_con_sentido(valor, que='el texto', minimo_letras=3):
    """Un motivo o una observación: que tenga palabras y no sea «.....» o «aaaa»."""
    texto = ' '.join((valor or '').split())
    if letras(texto) < minimo_letras or repite_letras(texto, 4):
        raise DatoInvalido(f'Escribí {que} con palabras (al menos {minimo_letras} letras).')
    if sin_sentido(texto):
        raise DatoInvalido(mensaje_sin_sentido(texto, que))
    return texto


def patente(valor):
    """AB123CD (Mercosur) o ABC123, con o sin guiones. Se guarda en mayúsculas y sin espacios."""
    texto = (valor or '').strip().upper().replace(' ', '')
    if not texto:
        raise DatoInvalido('Escribí la patente.')
    if not PATENTE.match(texto):
        raise DatoInvalido('La patente es como AB123CD o ABC123.')
    return texto


def para_form(funcion, *args, **kwargs):
    """Lo mismo, pero con el error de los formularios de Django."""
    from django import forms
    try:
        return funcion(*args, **kwargs)
    except DatoInvalido as e:
        raise forms.ValidationError(str(e))
