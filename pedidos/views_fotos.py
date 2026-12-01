"""Las fotos de la mudanza (ver pedidos/fotos.py): la pantalla para sacarlas, subirlas, borrarlas y verlas."""
from django.contrib import messages
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from usuarios.models import FotoPedido, Pedido
from usuarios.permisos import get_usuario_actual
from . import fotos
from .reglas import ErrorPedido


def _usuario_o_login(request):
    usuario = get_usuario_actual(request)
    if usuario is None:
        raise Http404  # sin sesión: el decorador del resto del sistema manda al login; acá no se dice nada
    return usuario


def _datos(foto):
    return {'id': foto.pk, 'url': reverse('pedidos_foto', args=[foto.pk]), 'momento': foto.momento,
            'borrar': reverse('pedidos_foto_borrar', args=[foto.pk]), 'hora': f'{timezone.localtime(foto.fecha):%H:%M}'}


def pantalla(request, id_pedido):
    """La pantalla del personal para sacar las fotos al llegar y al entregar."""
    usuario = get_usuario_actual(request)
    if usuario is None:
        return redirect('login')
    pedido = get_object_or_404(Pedido.objects.select_related('idUsuario'), pk=id_pedido)
    if not fotos.puede_ver(usuario, pedido):
        raise Http404
    if request.method == 'POST':  # sin JavaScript: el formulario común
        try:
            fotos.subir(pedido, usuario, request.POST.get('momento'), request.FILES.get('foto'))
            messages.success(request, 'Foto guardada.')
        except ErrorPedido as e:
            messages.error(request, str(e))
        return redirect('pedidos_fotos', id_pedido=id_pedido)
    momentos = list(fotos.momentos_de(pedido).values())
    return render(request, 'pedidos/fotos.html', {
        'pedido': pedido, 'momentos': momentos, 'puede_subir': fotos.puede_subir(usuario, pedido),
        'max_por_momento': fotos.MAX_POR_MOMENTO, 'usuario_actual': usuario})


@require_POST
def subir(request, id_pedido):
    """Sube una foto (la pantalla la manda ya achicada desde el celular)."""
    usuario = _usuario_o_login(request)
    pedido = get_object_or_404(Pedido, pk=id_pedido)
    try:
        foto = fotos.subir(pedido, usuario, request.POST.get('momento'), request.FILES.get('foto'))
    except ErrorPedido as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)
    return JsonResponse({'ok': True, 'foto': _datos(foto)})


def ver(request, id_foto):
    """Entrega la foto solo a quien la puede ver (no hay una dirección pública)."""
    usuario = _usuario_o_login(request)
    foto = get_object_or_404(FotoPedido.objects.select_related('idPedido'), pk=id_foto)
    if not fotos.puede_ver(usuario, foto.idPedido):
        raise Http404
    try:
        respuesta = FileResponse(foto.archivo.open('rb'))
    except FileNotFoundError:
        raise Http404
    respuesta['Cache-Control'] = 'private, max-age=3600'
    return respuesta


@require_POST
def borrar(request, id_foto):
    usuario = _usuario_o_login(request)
    foto = get_object_or_404(FotoPedido.objects.select_related('idPedido'), pk=id_foto)
    try:
        fotos.borrar(foto, usuario)
    except ErrorPedido as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=403)
    return JsonResponse({'ok': True})
