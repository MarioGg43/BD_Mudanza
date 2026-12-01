// Fotos de la mudanza (pedidos/_fotos_momento.html: en el relevamiento, en «Terminamos» y en la pantalla
// de fotos). Cada foto se achica en el celular antes de subirla (hasta 1600 px y JPEG), así no se gastan
// los datos del chofer ni el espacio del servidor. Se suben de a una, con su estado, y aparecen en la
// grilla sin recargar la página. Borrar pide confirmación.
(function () {
  const LADO = 1600;

  function achicar(archivo) {
    return new Promise((listo, error) => {
      const img = new Image();
      const url = URL.createObjectURL(archivo);
      img.onload = () => {
        const escala = Math.min(1, LADO / Math.max(img.width, img.height));
        const lienzo = document.createElement('canvas');
        lienzo.width = Math.round(img.width * escala);
        lienzo.height = Math.round(img.height * escala);
        lienzo.getContext('2d').drawImage(img, 0, 0, lienzo.width, lienzo.height);
        URL.revokeObjectURL(url);
        lienzo.toBlob((b) => (b ? listo(b) : error(new Error('no se pudo achicar'))), 'image/jpeg', 0.82);
      };
      img.onerror = () => { URL.revokeObjectURL(url); error(new Error('no es una imagen')); };
      img.src = url;
    });
  }

  function miniatura(foto) {
    const fig = document.createElement('figure');
    fig.className = 'foto-miniatura foto-nueva';
    fig.dataset.foto = foto.id;
    const hora = foto.hora || '';  // la hora del servidor (la de la empresa)
    fig.innerHTML = `<a href="${foto.url}" target="_blank" rel="noopener" data-ampliar><img src="${foto.url}" alt="Foto recién subida"></a>`
      + `<figcaption>${hora ? hora + ' · ' : ''}recién subida</figcaption>`
      + `<button type="button" class="foto-borrar" data-borrar="${foto.borrar}" aria-label="Borrar esta foto"><i class="bi bi-x-lg"></i></button>`;
    return fig;
  }

  function contar(seccion) {
    const n = seccion.querySelectorAll('[data-foto]').length;
    seccion.querySelector('[data-cuenta]').textContent = n;
    const vacio = seccion.querySelector('[data-vacio]');
    if (vacio) vacio.hidden = n > 0;
  }

  function estado(seccion, tipo, html) {
    const e = seccion.querySelector('[data-estado]');
    e.className = 'fotos-estado' + (tipo ? ' ' + tipo : '');
    e.innerHTML = html;
  }

  async function subir(seccion, archivos) {
    const csrf = seccion.querySelector('[name=csrfmiddlewaretoken]').value;
    const max = Number(seccion.dataset.max);
    let hechas = 0;
    const errores = [];
    const lista = [...archivos].slice(0, Math.max(0, max - seccion.querySelectorAll('[data-foto]').length));
    if (archivos.length > lista.length) errores.push(`Se pueden subir hasta ${max} fotos de este momento.`);
    for (const [i, archivo] of lista.entries()) {
      estado(seccion, 'subiendo', `<i class="bi bi-arrow-repeat girando"></i> Subiendo la foto ${i + 1} de ${lista.length}…`);
      try {
        const chica = await achicar(archivo);
        const datos = new FormData();
        datos.append('momento', seccion.dataset.momento);
        datos.append('foto', chica, 'foto.jpg');
        datos.append('csrfmiddlewaretoken', csrf);
        const r = await fetch(seccion.dataset.subir, { method: 'POST', body: datos });
        const j = await r.json().catch(() => ({}));
        if (!r.ok || !j.ok) throw new Error(j.error || 'No se pudo subir.');
        seccion.querySelector('[data-grilla]').append(miniatura(j.foto));
        hechas++;
        contar(seccion);
      } catch (e) {
        errores.push(e.message === 'no es una imagen' ? `«${archivo.name}» no es una foto.` : e.message);
      }
    }
    const texto = (hechas ? `Listo: ${hechas === 1 ? 'se guardó 1 foto' : `se guardaron ${hechas} fotos`}. ` : '')
      + [...new Set(errores)].join(' ');
    estado(seccion, errores.length ? 'mal' : 'ok', '');
    seccion.querySelector('[data-estado]').textContent = texto;
  }

  document.querySelectorAll('[data-fotos]').forEach((seccion) => {
    seccion.querySelectorAll('[data-elegir-foto]').forEach((input) => input.addEventListener('change', () => {
      if (input.files.length) subir(seccion, input.files);
      input.value = '';
    }));
    seccion.addEventListener('click', async (e) => {
      const boton = e.target.closest('[data-borrar]');
      if (!boton) return;
      const ok = await confirmar({ titulo: '¿Borrar esta foto?', mensaje: 'No se puede recuperar.', boton: 'Sí, borrarla', peligro: true });
      if (!ok) return;
      const datos = new FormData();
      datos.append('csrfmiddlewaretoken', seccion.querySelector('[name=csrfmiddlewaretoken]').value);
      const r = await fetch(boton.dataset.borrar, { method: 'POST', body: datos });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.ok) { avisar('No se pudo borrar', j.error || 'Probá de nuevo en un momento.'); return; }
      boton.closest('[data-foto]').remove();
      contar(seccion);
    });
  });
})();
