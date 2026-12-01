// Tocar una foto la abre en grande en una ventana (sin salir de la pantalla). Sin JavaScript, el
// enlace la abre en otra pestaña.
(function () {
  let ventana = null;
  function armar() {
    const div = document.createElement('div');
    div.className = 'modal fade';
    div.tabIndex = -1;
    div.setAttribute('aria-label', 'Foto en grande');
    div.innerHTML = '<div class="modal-dialog modal-dialog-centered modal-xl"><div class="modal-content bg-transparent border-0">'
      + '<div class="d-flex justify-content-between align-items-center mb-2 text-white"><span data-pie class="small"></span>'
      + '<button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal" aria-label="Cerrar"></button></div>'
      + '<img class="foto-grande" alt=""></div></div>';
    document.body.append(div);
    return div;
  }
  document.addEventListener('click', (e) => {
    const enlace = e.target.closest('a[data-ampliar]');
    if (!enlace || !window.bootstrap) return;
    e.preventDefault();
    ventana = ventana || armar();
    const img = ventana.querySelector('img');
    img.src = enlace.href;
    img.alt = (enlace.querySelector('img') || {}).alt || 'Foto';
    ventana.querySelector('[data-pie]').textContent = enlace.dataset.pie || '';
    bootstrap.Modal.getOrCreateInstance(ventana).show();
  });
})();
