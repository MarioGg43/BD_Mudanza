// Los botones de WhatsApp con un toque (tablero y detalle del pedido): el enlace abre WhatsApp con el
// mensaje listo en otra pestaña y, a la vez, se anota en el sistema que se le avisó al cliente.
(function () {
  if (window.avisosWhatsapp) return;  // por si la página lo carga dos veces
  window.avisosWhatsapp = true;
  document.addEventListener('click', (e) => {
    const boton = e.target.closest('a[data-aviso-wa]');
    if (!boton) return;
    const caja = boton.closest('[data-avisos-wa]');
    const datos = new FormData();
    datos.append('tipo', boton.dataset.tipo);
    if (boton.dataset.reprogramacion) datos.append('reprogramacion', boton.dataset.reprogramacion);
    datos.append('csrfmiddlewaretoken', caja.querySelector('[name=csrfmiddlewaretoken]').value);
    fetch(boton.dataset.avisoWa, { method: 'POST', body: datos, keepalive: true })
      .then((r) => {
        if (!r.ok) return;
        if (boton.hasAttribute('data-recargar')) { setTimeout(() => window.location.reload(), 800); return; }
        const fila = boton.closest('[data-fila-aviso]');
        const hecho = document.createElement('span');
        hecho.className = 'small fw-semibold text-success';
        hecho.innerHTML = '<i class="bi bi-check2-all me-1"></i>Avisado';
        boton.replaceWith(hecho);
        fila.classList.add('avisado');
        const cuenta = caja.querySelector('[data-cuenta-avisos]');
        if (cuenta) cuenta.textContent = caja.querySelectorAll('[data-fila-aviso]:not(.avisado)').length;
      })
      .catch(() => {});
  });
})();
