// Fecha y hora del pedido (pedir, modificar y reprogramar):
// - la fecha con un calendario en castellano (Flatpickr) que no deja elegir días pasados ni más de un año;
// - la lista de horas muestra solo las que se pueden elegir: ni las que ya pasaron ni las que no
//   llegan a la anticipación del servicio (data-anticipacion, en horas: «Pedir una mudanza» la cambia
//   según el servicio elegido). Si hoy son las 10:30 y se pide con 2 horas, la lista arranca en 12:30.
// - los días que la empresa no trabaja (data-cerrados: {fecha: motivo}) salen en gris y no se pueden elegir.
// El servidor revisa lo mismo (reglas._validar_fecha, _validar_hora y _validar_anticipacion): esto solo evita el error.
(function () {
  const dos = (n) => String(n).padStart(2, '0');
  const iso = (d) => d.getFullYear() + '-' + dos(d.getMonth() + 1) + '-' + dos(d.getDate());
  const hoyISO = () => iso(new Date());
  const PASO = 15; // minutos entre una hora y la siguiente de la lista

  // el primer momento que se puede elegir: ahora más la anticipación, redondeado a los 15 minutos siguientes
  function primerMomento(selectHora) {
    const horas = Number(selectHora.dataset.anticipacion || 0);
    const d = new Date(Date.now() + horas * 3600000 + 59999);   // + casi un minuto: la hora en curso ya pasó
    d.setSeconds(0, 0);
    d.setMinutes(Math.ceil(d.getMinutes() / PASO) * PASO);
    return d;
  }

  function ayudaDe(selectHora) {
    let ayuda = selectHora.parentElement.querySelector('[data-ayuda-hora]');
    if (!ayuda) {
      ayuda = document.createElement('div');
      ayuda.className = 'form-text';
      ayuda.dataset.ayudaHora = '';
      ayuda.setAttribute('role', 'status');
      selectHora.after(ayuda);
    }
    return ayuda;
  }

  // Esconde las horas que no se pueden elegir ese día y dice desde qué hora se puede
  function revisarHoras(selectHora, inputFecha) {
    const desde = primerMomento(selectHora);
    const horas = Number(selectHora.dataset.anticipacion || 0);
    const [a, me, d] = (inputFecha.value || '').split('-').map(Number);
    let primera = null, escondidas = 0;
    [...selectHora.options].forEach((o) => {
      if (!o.value) return;
      const [h, m] = o.value.split(':').map(Number);
      const no = Boolean(inputFecha.value) && new Date(a, me - 1, d, h, m) < desde;
      o.disabled = no;
      o.hidden = no;   // no aparece en la lista: al abrirla, arranca en la primera que se puede
      if (no) escondidas++;
      else if (!primera) primera = o.value;
    });
    if (selectHora.selectedOptions[0] && selectHora.selectedOptions[0].disabled) selectHora.value = '';
    const dia = inputFecha.value === hoyISO() ? 'Para hoy' : 'Para ese día';
    const porque = horas ? ` (se pide con ${horas} horas de anticipación)` : '';
    ayudaDe(selectHora).textContent = !escondidas ? ''
      : primera ? `${dia}, desde las ${primera}${porque}.` : `${dia} ya no quedan horarios${porque}: elegí otro día.`;
  }

  // El calendario arranca el primer día que tiene horarios. Si el día elegido ya no sirve (por ejemplo,
  // se cambió a un servicio que se pide con 24 horas), se borra y se dice desde cuándo se puede.
  function revisarCalendario(selectHora, inputFecha) {
    const fp = inputFecha._flatpickr;
    if (!fp) return '';
    const minimo = [inputFecha.dataset.min || '', iso(primerMomento(selectHora))].sort().pop();
    fp.set('minDate', minimo);   // Flatpickr a veces ya borra solo el día que quedó antes
    if (inputFecha.value && inputFecha.value < minimo) fp.clear();
    return minimo;
  }

  // para la pantalla que cambia la anticipación (el servicio elegido): window.fechaHora.revisar(selectHora)
  window.fechaHora = {
    revisar(selectHora) {
      const inputFecha = document.getElementById(selectHora.dataset.horaDe);
      if (!inputFecha) return;
      const antes = inputFecha.value;
      const minimo = revisarCalendario(selectHora, inputFecha);
      revisarHoras(selectHora, inputFecha);
      if (antes && minimo && antes < minimo) {   // el día elegido ya no sirve: se dice desde cuándo
        const desde = primerMomento(selectHora);
        const quien = selectHora.dataset.servicio ? `Con «${selectHora.dataset.servicio}» l` : 'L';
        ayudaDe(selectHora).textContent = `${quien}o más pronto es el ${dos(desde.getDate())}/${dos(desde.getMonth() + 1)} `
          + `a las ${dos(desde.getHours())}:${dos(desde.getMinutes())}: elegí de nuevo el día.`;
      }
    },
  };

  document.querySelectorAll('input[data-calendario]').forEach((input) => {
    const selectHora = document.querySelector('select[data-hora-de="' + input.id + '"]');
    const cerrados = input.dataset.cerrados ? JSON.parse(input.dataset.cerrados) : {};
    flatpickr(input, {
      disable: Object.keys(cerrados),
      // el día sin servicio, en gris y tachado, dice por qué al pasar el mouse (o con el lector de pantalla)
      onDayCreate: (_, __, fp, dia) => {
        const motivo = cerrados[iso(dia.dateObj)];
        if (!motivo) return;
        dia.classList.add('dia-cerrado');
        dia.title = `La empresa no trabaja ese día (${motivo})`;
        dia.setAttribute('aria-label', `${dia.getAttribute('aria-label') || ''}: la empresa no trabaja (${motivo})`);
      },
      locale: 'es',
      dateFormat: 'Y-m-d',            // lo que se manda al servidor
      altInput: true,
      // lo que ve la persona: «martes 17 de noviembre de 2026»; en los filtros, corta: «17/11/2026»
      altFormat: input.dataset.formato || 'l j \\de F \\de Y',
      minDate: input.dataset.min,
      maxDate: input.dataset.max,
      disableMobile: true,            // el mismo calendario también en el celular
      // en castellano el día y el mes van en minúscula: «sábado 7 de noviembre de 2026»
      formatDate: (fecha, formato) => formato === 'Y-m-d'
        ? flatpickr.formatDate(fecha, formato)
        : flatpickr.formatDate(fecha, formato, flatpickr.l10ns.es).toLowerCase(),
      onChange: (elegidas) => {
        if (selectHora) revisarHoras(selectHora, input);
        // filtros: «Hasta» no deja elegir un día anterior a «Desde»
        document.querySelectorAll('input[data-no-antes-de="' + input.id + '"]').forEach((hasta) => {
          if (hasta._flatpickr) hasta._flatpickr.set('minDate', elegidas[0] || null);
        });
        input.dispatchEvent(new Event('change', { bubbles: true })); // busca los vehículos libres
      },
    });
    // debajo de la fecha: qué días no se trabaja
    if (input.dataset.cerradosTexto && input._flatpickr) {
      const ayuda = document.createElement('div');
      ayuda.className = 'form-text dias-cerrados-ayuda';
      ayuda.innerHTML = '<i class="bi bi-calendar-x me-1" aria-hidden="true"></i>';
      ayuda.append(input.dataset.cerradosTexto);
      input._flatpickr.altInput.after(ayuda);
    }
    if (selectHora) {
      window.fechaHora.revisar(selectHora);
      // si la página queda abierta, cada minuto (y al abrir la lista) se saca la hora que va pasando
      setInterval(() => revisarHoras(selectHora, input), 60000);
      selectHora.addEventListener('focus', () => revisarHoras(selectHora, input));
      selectHora.addEventListener('mousedown', () => revisarHoras(selectHora, input));
    }
  });
  // al volver de filtrar, «Hasta» ya arranca desde el «Desde» elegido
  document.querySelectorAll('input[data-no-antes-de]').forEach((hasta) => {
    const desde = document.getElementById(hasta.dataset.noAntesDe);
    if (desde && desde.value && hasta._flatpickr) hasta._flatpickr.set('minDate', desde.value);
  });
})();
