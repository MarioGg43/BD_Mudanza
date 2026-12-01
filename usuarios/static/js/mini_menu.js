// Mini menú para elegir de una lista larga (las provincias del pedido): en lugar de la lista del navegador,
// un botón que al tocarlo despliega las opciones debajo, con un buscador arriba («cór» → Córdoba).
// El <select> original queda en el formulario, escondido: se envía igual y los demás scripts lo siguen
// leyendo y escuchando («change»). Se usa con <select data-mini-menu data-buscar="Buscar provincia…">.
(function () {
  const sinTildes = (t) => (t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
  let cerrarAbierto = null; // un mini menú abierto a la vez

  function armar(select) {
    if (select._miniMenu) return;
    const caja = document.createElement('div');
    caja.className = 'mini-menu';
    select.parentNode.insertBefore(caja, select);
    const boton = document.createElement('button');
    boton.type = 'button';
    boton.className = 'form-select mini-menu-boton';
    boton.id = `${select.id}_boton`;
    boton.setAttribute('aria-haspopup', 'listbox');
    boton.setAttribute('aria-expanded', 'false');
    caja.append(boton, select);
    select.classList.add('mini-menu-original');
    select.tabIndex = -1;
    select.setAttribute('aria-hidden', 'true');
    // la etiqueta («Provincia») ahora es del botón, y se lee junto con lo elegido
    const etiqueta = select.id && document.querySelector(`label[for="${select.id}"]`);
    if (etiqueta) {
      etiqueta.htmlFor = boton.id;
      etiqueta.id = etiqueta.id || `${boton.id}_etiqueta`;
      boton.setAttribute('aria-labelledby', `${etiqueta.id} ${boton.id}`);
    }

    const pintar = () => { boton.textContent = select.options[select.selectedIndex]?.text || ''; };
    pintar();
    select.addEventListener('change', pintar); // también si lo cambia otro script (el mapa)
    // lo que marca validar.js en el <select> (bien, mal, el error del servidor) se ve en el botón
    const copiarMarcas = () => {
      ['v-mal', 'v-bien', 'is-invalid'].forEach((k) => boton.classList.toggle(k, select.classList.contains(k)));
      const invalido = select.getAttribute('aria-invalid');
      if (invalido) boton.setAttribute('aria-invalid', invalido); else boton.removeAttribute('aria-invalid');
    };
    copiarMarcas();
    new MutationObserver(copiarMarcas).observe(select, { attributes: true, attributeFilter: ['class', 'aria-invalid'] });

    // el panel: el buscador arriba y las opciones debajo
    const panel = document.createElement('div');
    panel.className = 'mini-menu-panel';
    panel.hidden = true;
    const buscador = document.createElement('div');
    buscador.className = 'mini-menu-buscador';
    buscador.innerHTML = '<i class="bi bi-search" aria-hidden="true"></i>';
    const buscar = document.createElement('input');
    buscar.type = 'search';
    buscar.className = 'mini-menu-buscar';
    buscar.placeholder = select.dataset.buscar || 'Buscar…';
    buscar.autocomplete = 'off';
    buscar.setAttribute('aria-label', buscar.placeholder.replace('…', ''));
    buscar.setAttribute('role', 'combobox');
    buscar.setAttribute('aria-autocomplete', 'list');
    buscar.setAttribute('aria-expanded', 'true');
    buscador.append(buscar);
    const lista = document.createElement('ul');
    lista.className = 'mini-menu-lista';
    lista.id = `${select.id}_lista`;
    lista.setAttribute('role', 'listbox');
    buscar.setAttribute('aria-controls', lista.id);
    const vacio = document.createElement('p');
    vacio.className = 'mini-menu-vacio';
    vacio.hidden = true;
    panel.append(buscador, lista, vacio);
    caja.append(panel);

    const opciones = [...select.options].map((o, i) => {
      const li = document.createElement('li');
      li.id = `${select.id}_opcion${i}`;
      li.setAttribute('role', 'option');
      li.dataset.valor = o.value;
      const nombre = document.createElement('span');
      nombre.textContent = o.text;
      li.append(nombre);
      li.insertAdjacentHTML('beforeend', '<i class="bi bi-check2" aria-hidden="true"></i>');
      li._clave = sinTildes(o.text);
      li.addEventListener('mousedown', (e) => e.preventDefault()); // el foco queda en el buscador
      li.addEventListener('mousemove', () => { if (activa !== li) marcar(li, false); });
      li.addEventListener('click', () => elegir(li));
      lista.append(li);
      return li;
    });

    let activa = null;
    function marcar(li, mostrar = true) {
      opciones.forEach((x) => x.classList.toggle('activa', x === li));
      activa = li;
      if (li) {
        buscar.setAttribute('aria-activedescendant', li.id);
        if (mostrar) li.scrollIntoView({ block: 'nearest' });
      } else {
        buscar.removeAttribute('aria-activedescendant');
      }
    }
    const visibles = () => opciones.filter((li) => !li.hidden);
    function filtrar() {
      const q = sinTildes(buscar.value);
      // con una letra, las que empiezan con ella («t» → Tierra del Fuego, Tucumán); con más, también las que
      // la tienen en el medio («fe» → Santa Fe)
      opciones.forEach((li) => { li.hidden = Boolean(q) && !(q.length === 1 ? li._clave.startsWith(q) : li._clave.includes(q)); });
      const quedan = visibles();
      vacio.hidden = quedan.length > 0;
      vacio.textContent = `No hay ninguna con «${buscar.value.trim()}».`;
      // primero las que empiezan con lo escrito: «sa» → Salta antes que «Santa Cruz»
      marcar(q ? (quedan.find((li) => li._clave.startsWith(q)) || quedan[0] || null)
        : (opciones.find((li) => li.dataset.valor === select.value) || opciones[0]));
    }

    function abrir(letra) {
      if (cerrarAbierto && cerrarAbierto !== cerrar) cerrarAbierto(false);
      opciones.forEach((li) => li.setAttribute('aria-selected', li.dataset.valor === select.value ? 'true' : 'false'));
      panel.hidden = false;
      caja.classList.add('abierto');
      boton.setAttribute('aria-expanded', 'true');
      buscar.value = letra || '';
      filtrar();
      buscar.focus({ preventScroll: true });
      cerrarAbierto = cerrar;
    }
    function cerrar(volverAlBoton) {
      if (panel.hidden) return;
      panel.hidden = true;
      caja.classList.remove('abierto');
      boton.setAttribute('aria-expanded', 'false');
      if (cerrarAbierto === cerrar) cerrarAbierto = null;
      if (volverAlBoton) boton.focus();
    }
    function elegir(li) {
      const cambia = select.value !== li.dataset.valor;
      select.value = li.dataset.valor;
      pintar();
      cerrar(true);
      if (cambia) {
        select.dispatchEvent(new Event('input', { bubbles: true }));
        select.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }

    boton.addEventListener('click', () => (panel.hidden ? abrir() : cerrar(true)));
    boton.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); abrir(); }
      // empezar a escribir con el botón elegido ya busca: «c» → Catamarca, Chaco, Chubut…
      else if (e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); abrir(e.key); }
    });
    buscar.addEventListener('input', filtrar);
    buscar.addEventListener('keydown', (e) => {
      const quedan = visibles();
      const i = quedan.indexOf(activa);
      if (e.key === 'ArrowDown') { e.preventDefault(); marcar(quedan[Math.min(i + 1, quedan.length - 1)] || null); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); marcar(quedan[Math.max(i - 1, 0)] || null); }
      else if (e.key === 'Enter') { e.preventDefault(); if (activa) elegir(activa); } // no envía el formulario
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cerrar(true); }
      else if (e.key === 'Tab') cerrar(false);
    });
    document.addEventListener('click', (e) => { if (!caja.contains(e.target)) cerrar(false); });
    select._miniMenu = { boton, pintar };
  }

  // ---------------------------------------------------------------- sugerencias mientras se escribe
  // Para la localidad: se escribe en el campo y debajo aparecen las localidades de la provincia elegida
  // que coinciden («villa c» → Villa Carlos Paz…). Se puede dejar escrita una que no esté en la lista.
  // <input data-sugerencias data-provincia="provincia_origen" data-localidades-url="…/localidades_ar.json">
  // El archivo: {localidades: {provincia: [...]}, destacadas: {provincia: [...]}}. Las destacadas (las de
  // Salta que más pide la empresa) se muestran antes de escribir; en las demás provincias, al escribir.
  const MAX_SUGERENCIAS = 60;
  const listados = {}; // url → promesa con {provincia: [localidades]}, se baja una sola vez
  const listado = (url) => (listados[url] = listados[url] || fetch(url).then((r) => r.json()).catch(() => ({})));

  function armarSugerencias(input) {
    if (input._sugerencias) return;
    const provincia = input.form && input.form.querySelector(`[name="${input.dataset.provincia}"]`);
    const caja = document.createElement('div');
    caja.className = 'mini-menu';
    input.parentNode.insertBefore(caja, input);
    caja.append(input);
    input.removeAttribute('list');
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false');
    const panel = document.createElement('div');
    panel.className = 'mini-menu-panel';
    panel.hidden = true;
    const lista = document.createElement('ul');
    lista.className = 'mini-menu-lista';
    lista.id = `${input.id}_sugerencias`;
    lista.setAttribute('role', 'listbox');
    input.setAttribute('aria-controls', lista.id);
    const nota = document.createElement('p');
    nota.className = 'mini-menu-vacio';
    panel.append(lista, nota);
    caja.append(panel);

    let opciones = [], activa = null, pedido = 0;
    function marcarSugerencia(li, mostrar = true) {
      opciones.forEach((x) => x.classList.toggle('activa', x === li));
      activa = li;
      if (li) { input.setAttribute('aria-activedescendant', li.id); if (mostrar) li.scrollIntoView({ block: 'nearest' }); }
      else input.removeAttribute('aria-activedescendant');
    }
    function cerrarSugerencias() {
      panel.hidden = true;
      caja.classList.remove('abierto');
      input.setAttribute('aria-expanded', 'false');
      marcarSugerencia(null);
    }
    function elegirSugerencia(li) {
      input.value = li.dataset.valor;
      cerrarSugerencias();
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
      cerrarSugerencias(); // el «input» de arriba la volvería a abrir
    }
    // lo escrito, resaltado en cada nombre (sin tildes, el largo del nombre no cambia)
    function renglon(nombre, q, i) {
      const li = document.createElement('li');
      li.id = `${input.id}_sug${i}`;
      li.setAttribute('role', 'option');
      li.dataset.valor = nombre;
      const span = document.createElement('span');
      const desde = q ? sinTildes(nombre).indexOf(q) : -1;
      if (desde >= 0) {
        const b = document.createElement('b');
        b.textContent = nombre.slice(desde, desde + q.length);
        span.append(nombre.slice(0, desde), b, nombre.slice(desde + q.length));
      } else span.textContent = nombre;
      li.append(span);
      li.addEventListener('mousedown', (e) => e.preventDefault());
      li.addEventListener('mousemove', () => { if (activa !== li) marcarSugerencia(li, false); });
      li.addEventListener('click', () => elegirSugerencia(li));
      return li;
    }
    async function mostrar() {
      const turno = ++pedido;
      const prov = provincia ? provincia.value : '';
      const datos = await listado(input.dataset.localidadesUrl);
      const todas = (datos.localidades || {})[prov] || [];
      const destacadas = (datos.destacadas || {})[prov] || [];
      if (turno !== pedido || document.activeElement !== input) return; // ya se escribió otra cosa o se fue del campo
      const q = sinTildes(input.value);
      let encontradas;
      if (q) {
        const empiezan = [], contienen = [];
        todas.forEach((n) => { const s = sinTildes(n); if (s.startsWith(q)) empiezan.push(n); else if (s.includes(q)) contienen.push(n); });
        encontradas = empiezan.concat(contienen);
      } else encontradas = destacadas;
      const exacta = encontradas.length === 1 && sinTildes(encontradas[0]) === q;
      if (!todas.length || exacta) { cerrarSugerencias(); return; }
      lista.replaceChildren(...encontradas.slice(0, MAX_SUGERENCIAS).map((n, i) => renglon(n, q, i)));
      opciones = [...lista.children];
      if (!q && !destacadas.length) nota.textContent = `Escribí para buscar entre las ${todas.length} localidades de ${prov}.`;
      else if (!encontradas.length) nota.textContent = `No está en la lista de ${prov}: si es correcta, dejala escrita así.`;
      else if (!q) nota.textContent = `Las más pedidas. Escribí para buscar entre las ${todas.length} localidades de ${prov}.`;
      else if (encontradas.length > MAX_SUGERENCIAS) nota.textContent = 'Hay más: seguí escribiendo para achicar la lista.';
      else nota.textContent = '';
      nota.hidden = !nota.textContent;
      panel.hidden = false;
      caja.classList.add('abierto');
      input.setAttribute('aria-expanded', 'true');
      marcarSugerencia(q && opciones.length ? opciones[0] : null);
      lista.scrollTop = 0;
    }

    // si lo escrito es una localidad del listado oficial, validar.js no la frena aunque parezca escrita
    // al azar («Armstrong», «Riacho He-He»); el servidor hace lo mismo (provincias.es_localidad_oficial)
    async function revisarOficial() {
      const datos = await listado(input.dataset.localidadesUrl);
      const todas = (datos.localidades || {})[provincia ? provincia.value : ''] || [];
      const q = sinTildes(input.value);
      const oficial = Boolean(q) && todas.some((n) => sinTildes(n) === q);
      if (oficial === (input.dataset.oficial === '1')) return;
      if (oficial) input.dataset.oficial = '1'; else delete input.dataset.oficial;
      if (input.value.trim() && window.validarCampo) window.validarCampo.revisar(input);
    }
    revisarOficial();
    input.addEventListener('focus', mostrar);
    input.addEventListener('input', (e) => { revisarOficial(); if (e.isTrusted) mostrar(); });
    if (provincia) provincia.addEventListener('change', revisarOficial);
    input.addEventListener('keydown', (e) => {
      if (panel.hidden) {
        if (e.key === 'ArrowDown') { e.preventDefault(); mostrar(); }
        return;
      }
      const i = opciones.indexOf(activa);
      if (e.key === 'ArrowDown') { e.preventDefault(); marcarSugerencia(opciones[Math.min(i + 1, opciones.length - 1)] || null); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); marcarSugerencia(i > 0 ? opciones[i - 1] : null); }
      else if (e.key === 'Enter' && activa) { e.preventDefault(); elegirSugerencia(activa); } // no envía el formulario
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cerrarSugerencias(); }
    });
    input.addEventListener('blur', cerrarSugerencias);
    if (provincia) provincia.addEventListener('change', cerrarSugerencias);
    input._sugerencias = true;
  }

  const preparar = () => {
    document.querySelectorAll('select[data-mini-menu]').forEach(armar);
    document.querySelectorAll('input[data-sugerencias]').forEach(armarSugerencias);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', preparar);
  else preparar();
})();
