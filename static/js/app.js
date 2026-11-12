/* REXORA Web · interacción del sitio (sin dependencias). */
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const CART_KEY = 'rx_carrito';
  const GARAGE_KEY = 'rx_garaje';

  const store = {
    get(key, fallback) { try { const v = JSON.parse(localStorage.getItem(key)); return v ?? fallback; } catch { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* navegador sin almacenamiento */ } },
  };
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) n.append(kid.nodeType ? kid : document.createTextNode(kid));
    return n;
  };
  const svgUse = (id, cls = '', viewBox) => {
    const ns = 'http://www.w3.org/2000/svg';
    const s = document.createElementNS(ns, 'svg');
    if (cls) s.setAttribute('class', cls);
    if (viewBox) s.setAttribute('viewBox', viewBox);
    s.setAttribute('aria-hidden', 'true');
    const u = document.createElementNS(ns, 'use');
    u.setAttribute('href', '#' + id);
    s.append(u);
    return s;
  };
  const partSvg = id => svgUse(id, 'ill', '0 0 120 120');

  /* ---------- Fotos que no cargan: se muestra la ilustración de la categoría ---------- */
  function imageFallback(img) {
    const box = img.closest('.media, .main-img');
    if (!box || box.classList.contains('noimg')) return;
    box.classList.add('noimg');
    box.classList.remove('zoom');
    img.replaceWith(partSvg(img.dataset.fallback || 'p-oilfilter'), el('span', { text: 'Foto no disponible' }));
    const thumbs = box.closest('.gallery')?.querySelector('.thumbs');
    if (thumbs) thumbs.hidden = true;
  }
  document.addEventListener('error', e => { if (e.target.matches?.('img[data-fallback]')) imageFallback(e.target); }, true);
  $$('img[data-fallback]').forEach(img => { if (img.complete && img.naturalWidth === 0) imageFallback(img); });

  /* ---------- Avisos (toasts): transiciones, se pueden interrumpir ---------- */
  const toaster = $('[data-toaster]');
  function toast(text, opts = {}) {
    if (!toaster) return;
    const t = el('div', { class: 'toast enter', role: 'status' }, svgUse(opts.icon || 'i-check'), el('span', { text }));
    if (opts.action) t.append(el('button', { type: 'button', text: opts.action, onclick: () => { opts.onAction?.(); close(); } }));
    toaster.append(t);
    while (toaster.children.length > 3) toaster.firstElementChild.remove();
    requestAnimationFrame(() => requestAnimationFrame(() => t.classList.remove('enter')));
    let left = opts.duration || 4000, started = Date.now(), timer;
    const run = () => { started = Date.now(); timer = setTimeout(close, left); };
    const pause = () => { clearTimeout(timer); left -= Date.now() - started; };
    function close() {
      clearTimeout(timer);
      t.classList.add('leave');
      t.addEventListener('transitionend', () => t.remove(), { once: true });
      setTimeout(() => t.remove(), 400);
    }
    t.addEventListener('mouseenter', pause);
    t.addEventListener('mouseleave', run);
    document.addEventListener('visibilitychange', () => (document.hidden ? pause() : run()));
    run();
    return close;
  }

  /* ---------- Capas: la tecla ESC cierra solo la de arriba ---------- */
  const scrim = $('[data-scrim]');
  const layers = [];
  function openLayer(node, onClose) {
    layers.push({ node, onClose, back: document.activeElement });
    scrim?.classList.add('open');
  }
  function closeTop() {
    const top = layers.pop();
    if (!top) return false;
    top.onClose();
    if (!layers.length) scrim?.classList.remove('open');
    top.back?.focus?.({ preventScroll: true });
    return true;
  }
  scrim?.addEventListener('click', () => closeTop());

  /* ---------- Carrito ---------- */
  const cart = {
    items() { return store.get(CART_KEY, []).filter(i => i && i.sku && i.cantidad > 0); },
    save(items) { store.set(CART_KEY, items); updateCount(); },
    add(sku, qty = 1) {
      const items = this.items();
      const found = items.find(i => i.sku === sku);
      if (found) found.cantidad = Math.min(99, found.cantidad + qty); else items.push({ sku, cantidad: Math.min(99, qty) });
      this.save(items);
    },
    set(sku, qty) {
      const items = this.items();
      const found = items.find(i => i.sku === sku);
      if (found) found.cantidad = Math.max(1, Math.min(99, qty));
      this.save(items);
    },
    remove(sku) {
      const items = this.items();
      const idx = items.findIndex(i => i.sku === sku);
      const [gone] = idx >= 0 ? items.splice(idx, 1) : [];
      this.save(items);
      return { item: gone, index: idx };
    },
    restore({ item, index }) {
      if (!item) return;
      const items = this.items();
      items.splice(Math.max(0, index), 0, item);
      this.save(items);
    },
    count() { return this.items().reduce((n, i) => n + i.cantidad, 0); },
  };

  function updateCount(bump = false) {
    const n = cart.count();
    $$('.cart-count').forEach(badge => {
      badge.dataset.n = n;
      const span = $('[data-cart-count]', badge);
      if (!span) return;
      if (bump && !reduced.matches) {
        span.classList.add('bump');
        setTimeout(() => { span.textContent = n > 99 ? '99+' : n; span.classList.remove('bump'); }, 120);
      } else span.textContent = n > 99 ? '99+' : n;
    });
  }

  async function priceCart(entrega = 'tienda') {
    const items = cart.items();
    if (!items.length) return { lineas: [], subtotal_cents: 0, total_cents: 0, anticipo_cents: 0 };
    const r = await fetch('/api/carrito', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items, entrega }) });
    if (!r.ok) throw new Error('carrito');
    const data = await r.json();
    // Quita del carrito lo que ya no se publica.
    const valid = new Set(data.lineas.map(l => l.sku));
    if (items.some(i => !valid.has(i.sku))) cart.save(items.filter(i => valid.has(i.sku)));
    return data;
  }

  function lineNode(l, onChange) {
    const thumb = el('a', { class: 'thumb', href: l.url, tabindex: '-1', 'aria-hidden': 'true' },
      l.imagen ? el('img', { src: l.imagen, alt: '', loading: 'lazy', width: 72, height: 72 }) : partSvg(l.icono));
    const input = el('input', { type: 'number', min: 1, max: 99, value: l.cantidad, inputmode: 'numeric', 'aria-label': 'Cantidad de ' + l.nombre });
    const stepBtn = (d, label) => el('button', { type: 'button', 'aria-label': label, text: d < 0 ? '−' : '+',
      onclick: () => { const v = Math.max(1, Math.min(99, (+input.value || 1) + d)); input.value = v; cart.set(l.sku, v); onChange(); } });
    input.addEventListener('change', () => { const v = Math.max(1, Math.min(99, +input.value || 1)); input.value = v; cart.set(l.sku, v); onChange(); });
    const row = el('div', { class: 'line' },
      thumb,
      el('div', {},
        el('span', { class: 'brand', text: l.marca }),
        el('div', {}, el('a', { class: 'lname', href: l.url, text: l.nombre })),
        el('span', { class: 'pn' }, el('span', { text: l.numero_parte }), el('span', { text: l.sku })),
        l.origen === 'pedido' ? el('div', { class: 'avail pedido', style: 'margin-top:4px' }, svgUse('i-clock'), 'Sobre pedido para esta cantidad') : null),
      el('div', { class: 'right' },
        el('strong', { class: 'price', style: 'font-size:16px', text: l.total || 'Por confirmar' }),
        el('div', { class: 'qty sm' }, stepBtn(-1, 'Quitar una'), input, stepBtn(1, 'Agregar una')),
        el('button', { type: 'button', class: 'rm', text: 'Quitar', onclick: () => {
          const undo = cart.remove(l.sku);
          row.style.opacity = '0';
          setTimeout(onChange, 180);
          toast('Quitaste ' + l.nombre, { icon: 'i-info', action: 'Deshacer', onAction: () => { cart.restore(undo); onChange(); } });
        } })));
    return row;
  }

  function renderLines(box, data, onChange) {
    box.replaceChildren();
    if (!data.lineas.length) {
      box.append(el('div', { class: 'empty', style: 'grid-template-columns:1fr;text-align:center;margin:12px 0' },
        el('div', {}, el('h2', { text: 'Tu carrito está vacío' }), el('p', { text: 'Busca por vehículo o número de parte y agrega lo que necesites.' }),
          el('div', { class: 'actions', style: 'justify-content:center' }, el('a', { class: 'btn btn-primary', href: '/refacciones', text: 'Ver refacciones' })))));
      return;
    }
    const groups = [['tienda', 'Disponible en tienda', 'i-store'], ['pedido', 'Sobre pedido', 'i-clock']];
    for (const [key, title, icon] of groups) {
      const lines = data.lineas.filter(l => l.origen === key);
      if (!lines.length) continue;
      box.append(el('h3', { class: 'group-title' }, svgUse(icon, '', '0 0 24 24'), title));
      lines.forEach(l => box.append(lineNode(l, onChange)));
    }
  }

  function fillSums(root, data) {
    $$('[data-sum]', root).forEach(n => { n.textContent = data[n.dataset.sum] || ''; });
    const dep = $('[data-deposit-row]', root);
    if (dep) dep.hidden = !data.anticipo_cents;
  }

  const drawer = $('#cart-drawer');
  async function refreshDrawer() {
    if (!drawer) return;
    const box = $('[data-cart-lines]', drawer);
    try {
      const data = await priceCart();
      renderLines(box, data, refreshDrawer);
      $('[data-cart-foot]', drawer).hidden = !data.lineas.length;
      fillSums(drawer, data);
    } catch {
      box.replaceChildren(el('p', { class: 'muted', style: 'padding:20px 0', text: 'No pudimos actualizar el carrito. Revisa tu conexión.' }));
    }
    refreshCartPage();
  }
  function openCart() {
    if (!drawer || drawer.classList.contains('open')) return;
    drawer.inert = false;
    drawer.setAttribute('aria-hidden', 'false');
    drawer.classList.add('open');
    openLayer(drawer, () => { drawer.classList.remove('open'); drawer.setAttribute('aria-hidden', 'true'); drawer.inert = true; });
    refreshDrawer();
    setTimeout(() => $('[data-close-cart]', drawer)?.focus({ preventScroll: true }), 60);
  }
  $$('[data-open-cart]').forEach(b => b.addEventListener('click', openCart));
  $$('[data-close-cart]').forEach(b => b.addEventListener('click', () => closeTop()));

  // Página completa del carrito.
  const cartPage = $('[data-cart-page]');
  async function refreshCartPage() {
    if (!cartPage) return;
    const box = $('[data-cart-page-lines]', cartPage);
    try {
      const data = await priceCart();
      renderLines(box, data, () => { refreshCartPage(); updateCount(); });
      $('[data-cart-summary]', cartPage).hidden = !data.lineas.length;
      fillSums(cartPage, data);
    } catch {
      box.replaceChildren(el('p', { class: 'muted', text: 'No pudimos actualizar el carrito. Revisa tu conexión.' }));
    }
  }

  // Botón «Agregar»: la etiqueta cambia con un desenfoque breve.
  document.addEventListener('click', e => {
    const btn = e.target.closest('[data-add]');
    if (!btn) return;
    const qtyInput = btn.dataset.qtyFrom ? $(btn.dataset.qtyFrom) : null;
    const qty = Math.max(1, Math.min(99, +(qtyInput?.value || 1)));
    cart.add(btn.dataset.add, qty);
    updateCount(true);
    const lbl = $('.lbl', btn);
    if (lbl && !btn.dataset.busy) {
      btn.dataset.busy = '1';
      const original = lbl.innerHTML;
      btn.classList.add('swap');
      setTimeout(() => { lbl.replaceChildren(svgUse('i-check'), 'Agregado'); btn.classList.remove('swap'); }, 160);
      setTimeout(() => { btn.classList.add('swap'); }, 1500);
      setTimeout(() => { lbl.innerHTML = original; btn.classList.remove('swap'); delete btn.dataset.busy; }, 1660);
    }
    toast((qty > 1 ? qty + ' × ' : '') + (btn.dataset.name || 'Pieza') + ' en tu carrito', { action: 'Ver carrito', onAction: openCart });
    if (drawer?.classList.contains('open')) refreshDrawer();
  });

  /* ---------- Buscador con sugerencias (sin animación: se usa a cada rato) ---------- */
  function setupSuggest(input) {
    const box = document.getElementById(input.getAttribute('aria-controls'));
    if (!box) return;
    let timer, ctrl, active = -1, lastQ = '';
    const options = () => $$('a', box);
    const close = () => { box.hidden = true; input.setAttribute('aria-expanded', 'false'); active = -1; input.removeAttribute('aria-activedescendant'); };
    const mark = i => {
      const opts = options();
      opts.forEach((o, j) => o.setAttribute('aria-selected', j === i ? 'true' : 'false'));
      active = i;
      if (opts[i]) { input.setAttribute('aria-activedescendant', opts[i].id); opts[i].scrollIntoView({ block: 'nearest' }); }
    };
    let uid = 0;
    const option = (href, ...kids) => el('a', { href, role: 'option', id: box.id + '-o' + (uid++), 'aria-selected': 'false' }, ...kids);
    function render(data, q) {
      box.replaceChildren();
      if (data.vehiculos.length) {
        box.append(el('h4', { text: 'Vehículos' }));
        data.vehiculos.forEach(v => box.append(option('/buscar?q=' + encodeURIComponent(v.texto), el('span', { class: 'thumb' }, svgUse('i-car')), el('span', { text: v.texto }))));
      }
      if (data.categorias.length) {
        box.append(el('h4', { text: 'Categorías' }));
        data.categorias.forEach(c => box.append(option('/refacciones/' + c.slug, el('span', { class: 'thumb' }, partSvg(c.icono)), el('span', { text: c.nombre }))));
      }
      if (data.productos.length) {
        box.append(el('h4', { text: 'Refacciones' }));
        data.productos.forEach(p => box.append(option('/refaccion/' + encodeURIComponent(p.sku),
          el('span', { class: 'thumb' }, p.imagenes?.length ? el('img', { src: p.imagenes[0], alt: '', loading: 'lazy' }) : partSvg('p-oilfilter')),
          el('span', {}, el('span', { text: p.nombre }), el('br'), el('small', { class: 'mono muted', text: p.marca + ' · ' + p.numero_parte })),
          el('span', { class: 'meta', text: p.precio_cents != null ? '$' + (p.precio_cents / 100).toLocaleString('es-MX', { minimumFractionDigits: 2 }) : 'Cotizar' }))));
      }
      if (!data.vehiculos.length && !data.categorias.length && !data.productos.length) {
        box.append(el('div', { class: 'empty-s', style: 'padding:12px 10px;color:var(--ink-2);font-size:14px', text: 'Sin coincidencias rápidas. Presiona Enter para buscar en todo el catálogo.' }));
      }
      box.append(option('/buscar?q=' + encodeURIComponent(q), el('span', { class: 'thumb' }, svgUse('i-search')), el('span', {}, 'Buscar «', el('strong', { text: q }), '» en todo el catálogo')));
      box.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      active = -1;
    }
    input.addEventListener('input', () => {
      const q = input.value.trim();
      clearTimeout(timer);
      if (q.length < 2) { close(); return; }
      timer = setTimeout(async () => {
        if (q === lastQ && !box.hidden) return;
        ctrl?.abort();
        ctrl = new AbortController();
        try {
          const r = await fetch('/api/sugerencias?q=' + encodeURIComponent(q), { signal: ctrl.signal });
          if (!r.ok) return;
          const data = await r.json();
          if (input.value.trim() !== q) return;
          lastQ = q;
          render(data, q);
        } catch { /* cancelado o sin red */ }
      }, 110);
    });
    input.addEventListener('keydown', e => {
      const opts = options();
      if (e.key === 'ArrowDown' && !box.hidden) { e.preventDefault(); mark((active + 1) % opts.length); }
      else if (e.key === 'ArrowUp' && !box.hidden) { e.preventDefault(); mark(active <= 0 ? opts.length - 1 : active - 1); }
      else if (e.key === 'Enter' && active >= 0 && opts[active]) { e.preventDefault(); location.href = opts[active].href; }
      else if (e.key === 'Escape' && !box.hidden) { e.preventDefault(); e.stopPropagation(); close(); }
    });
    input.addEventListener('focus', () => { if (lastQ && input.value.trim() === lastQ && box.children.length) { box.hidden = false; input.setAttribute('aria-expanded', 'true'); } });
    document.addEventListener('pointerdown', e => { if (!box.hidden && !box.contains(e.target) && e.target !== input) close(); });
    input.form?.addEventListener('submit', e => { if (!input.value.trim()) { e.preventDefault(); input.focus(); } });
  }
  $$('[data-suggest]').forEach(setupSuggest);

  const visibleSearch = () => $$('[data-suggest]').find(i => i.offsetParent !== null);
  document.addEventListener('keydown', e => {
    if (e.key === '/' && !e.ctrlKey && !e.metaKey && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) && !document.activeElement?.isContentEditable) {
      const i = visibleSearch();
      if (i) { e.preventDefault(); i.focus(); i.select(); }
    }
  });
  $$('[data-focus-search]').forEach(a => a.addEventListener('click', e => {
    const i = $$('[data-suggest]').find(n => n.offsetParent !== null);
    if (i) { e.preventDefault(); i.focus(); scrollTo({ top: 0, behavior: reduced.matches ? 'auto' : 'smooth' }); }
  }));

  /* ---------- Vehículo: selector en cascada, garaje y cookie ---------- */
  const makesCache = { list: null, models: {} };
  const getJSON = async url => { const r = await fetch(url); if (!r.ok) throw new Error(url); return r.json(); };
  const title = s => (s || '').toLowerCase().replace(/(^|\s)\S/g, c => c.toUpperCase());
  const vLabel = v => [title(v.marca), title(v.modelo), v.anio, v.motor].filter(Boolean).join(' ');
  function readVehicleCookie() {
    const m = document.cookie.match(/(?:^|;\s*)rx_vehiculo=([^;]*)/);
    if (!m) return null;
    try { return JSON.parse(decodeURIComponent(m[1])); } catch { return null; }
  }
  function saveVehicle(v) {
    if (v) {
      document.cookie = 'rx_vehiculo=' + encodeURIComponent(JSON.stringify(v)) + ';path=/;max-age=' + 60 * 60 * 24 * 365 + ';samesite=lax';
      const garage = store.get(GARAGE_KEY, []).filter(g => vLabel(g) !== vLabel(v));
      garage.unshift(v);
      store.set(GARAGE_KEY, garage.slice(0, 4));
    } else {
      document.cookie = 'rx_vehiculo=;path=/;max-age=0;samesite=lax';
    }
  }
  const fill = (select, values, placeholder) => {
    select.replaceChildren(el('option', { value: '', text: placeholder }), ...values.map(v => typeof v === 'string' ? el('option', { value: v, text: title(v) }) : el('option', { value: v.value, text: v.text })));
  };
  async function setupVehicleForm(form, preset) {
    const s = name => $(`[data-v="${name}"]`, form);
    const [mk, md, yr, mt] = ['marca', 'modelo', 'anio', 'motor'].map(s);
    if (!mk || form.dataset.ready) return;
    form.dataset.ready = '1';
    try { makesCache.list ||= await getJSON('/api/vehiculos'); } catch { return; }
    fill(mk, makesCache.list, mk.options[0]?.text || 'Marca');
    const years = [];
    for (let y = new Date().getFullYear() + 1; y >= 1960; y--) years.push({ value: String(y), text: String(y) });
    async function onMake() {
      md.disabled = yr.disabled = mt.disabled = true;
      fill(md, [], md.options[0]?.text || 'Modelo'); fill(mt, [], 'Motor');
      if (!mk.value) return;
      try { makesCache.models[mk.value] ||= await getJSON('/api/vehiculos/' + encodeURIComponent(mk.value)); } catch { return; }
      fill(md, makesCache.models[mk.value], 'Modelo');
      md.disabled = false;
    }
    async function onModel() {
      yr.disabled = mt.disabled = !md.value;
      if (!yr.options.length || yr.options.length < 2) fill(yr, years, 'Año');
      fill(mt, [], 'Motor');
      if (!md.value) return;
      try {
        const motors = await getJSON('/api/motores?modelo=' + encodeURIComponent(md.value));
        fill(mt, motors.map(m => ({ value: m.motor, text: m.motor + (m.cilindros ? ' · ' + m.cilindros + ' cil.' : '') })), motors.length ? 'Motor' : 'Motor (sin datos)');
        mt.disabled = !motors.length;
      } catch { /* sin motores */ }
    }
    mk.addEventListener('change', onMake);
    md.addEventListener('change', onModel);
    if (preset?.marca) {
      mk.value = preset.marca; await onMake();
      if (preset.modelo) { md.value = preset.modelo; await onModel(); }
      if (preset.anio) yr.value = String(preset.anio);
      if (preset.motor) mt.value = preset.motor;
    }
    form.addEventListener('submit', e => {
      e.preventDefault();
      if (!mk.value || !md.value) { (mk.value ? md : mk).focus(); return; }
      const v = { marca: mk.value, modelo: md.value, anio: yr.value ? +yr.value : null, motor: mt.value || null };
      saveVehicle(v);
      if (form.hasAttribute('data-inline')) location.href = '/refacciones';
      else location.reload();
    });
  }

  const modal = $('#vehicle-modal');
  function renderGarage() {
    const wrap = $('[data-garage]', modal);
    const list = $('[data-garage-list]', modal);
    const garage = store.get(GARAGE_KEY, []);
    const current = readVehicleCookie();
    wrap.hidden = !garage.length && !current;
    list.replaceChildren(...garage.map(v => el('button', { type: 'button', class: 'chip' + (current && vLabel(current) === vLabel(v) ? ' on' : ''), text: vLabel(v),
      onclick: () => { saveVehicle(v); location.reload(); } })));
    if (current) list.append(el('button', { type: 'button', class: 'chip', onclick: () => { saveVehicle(null); location.reload(); } }, svgUse('i-x'), 'Quitar vehículo'));
  }
  function openVehicle() {
    if (!modal || modal.open) return;
    setupVehicleForm($('[data-vehicle-form]', modal), readVehicleCookie());
    renderGarage();
    modal.showModal();
  }
  $$('[data-open-vehicle]').forEach(b => b.addEventListener('click', openVehicle));
  $$('[data-close-modal]').forEach(b => b.addEventListener('click', () => b.closest('dialog')?.close()));
  modal?.addEventListener('click', e => { if (e.target === modal) modal.close(); });
  $$('[data-vehicle-form][data-inline]').forEach(f => setupVehicleForm(f, readVehicleCookie()));
  $$('[data-clear-vehicle]').forEach(b => b.addEventListener('click', () => { saveVehicle(null); location.reload(); }));

  /* ---------- Pestañas (buscador del inicio y ficha) ---------- */
  function setupTabs(list) {
    const tabs = $$('[role="tab"]', list);
    let ink = $('.tab-ink', list);
    const place = tab => {
      if (!ink) return;
      ink.style.width = '1px';
      ink.style.transform = `translateX(${tab.offsetLeft}px) scaleX(${tab.offsetWidth})`;
    };
    const select = (tab, focus) => {
      tabs.forEach(t => {
        const on = t === tab;
        t.setAttribute('aria-selected', on ? 'true' : 'false');
        t.tabIndex = on ? 0 : -1;
        const panel = document.getElementById(t.getAttribute('aria-controls'));
        if (panel) panel.hidden = !on;
      });
      place(tab);
      if (focus) tab.focus();
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => select(t));
      t.addEventListener('keydown', e => {
        const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
        if (d) { e.preventDefault(); select(tabs[(i + d + tabs.length) % tabs.length], true); }
      });
    });
    const current = tabs.find(t => t.getAttribute('aria-selected') === 'true') || tabs[0];
    if (current) requestAnimationFrame(() => place(current));
    addEventListener('resize', () => place(tabs.find(t => t.getAttribute('aria-selected') === 'true')));
  }
  $$('[role="tablist"]').forEach(setupTabs);

  /* ---------- Menús desplegables (crecen desde su botón) ---------- */
  document.addEventListener('click', e => {
    const btn = e.target.closest('[data-menu]');
    const openMenus = $$('.menu.open');
    if (btn) {
      const menu = document.getElementById(btn.getAttribute('aria-controls'));
      const willOpen = !menu.classList.contains('open');
      openMenus.forEach(m => { m.classList.remove('open'); $(`[aria-controls="${m.id}"]`)?.setAttribute('aria-expanded', 'false'); });
      if (willOpen) { menu.classList.add('open'); btn.setAttribute('aria-expanded', 'true'); }
      return;
    }
    if (!e.target.closest('.menu')) openMenus.forEach(m => { m.classList.remove('open'); $(`[aria-controls="${m.id}"]`)?.setAttribute('aria-expanded', 'false'); });
  });

  /* ---------- Catálogo: filtros sin recargar la página ---------- */
  const results = $('#results');
  const filters = $('[data-filters]');
  async function loadResults(url, push = true) {
    if (!results) { location.href = url; return; }
    results.classList.add('loading');
    try {
      const r = await fetch(url, { headers: { 'X-Parcial': '1' } });
      if (!r.ok) throw new Error();
      const html = await r.text();
      results.innerHTML = html;
      if (push) history.pushState({ parcial: true }, '', url);
      syncFilters(new URL(url, location.href));
      applyView();
      loadCatalogs();
    } catch {
      location.href = url;
      return;
    }
    results.classList.remove('loading');
  }
  function filterURL() {
    const data = new FormData(filters);
    const params = new URLSearchParams();
    for (const [k, v] of data) if (v !== '') params.append(k, v);
    return filters.getAttribute('action') + (params.toString() ? '?' + params : '');
  }
  function syncFilters(url) {
    if (!filters) return;
    const p = url.searchParams;
    $$('input', filters).forEach(i => {
      if (i.type === 'checkbox') i.checked = p.getAll(i.name).includes(i.value);
      else if (i.type === 'radio') i.checked = (p.get(i.name) || '') === i.value;
      else if (i.type !== 'hidden') i.value = p.get(i.name) || '';
      else if (i.name === 'orden') i.value = p.get('orden') || 'relevancia';
    });
  }
  if (filters) {
    filters.addEventListener('change', e => {
      if (e.target.matches('[data-price]')) return;
      // Cambiar entre «mi vehículo» y «todas» cambia los conteos: se recarga completa.
      if (e.target.name === 'compat' && e.target.value === 'todas') { location.href = filterURL(); return; }
      loadResults(filterURL());
    });
    filters.addEventListener('submit', e => { e.preventDefault(); loadResults(filterURL()); });
    const sheetOpen = () => { filters.classList.add('open'); openLayer(filters, () => filters.classList.remove('open')); };
    document.addEventListener('click', e => { if (e.target.closest('[data-open-filters]')) sheetOpen(); });
    $$('[data-close-filters]', filters).forEach(b => b.addEventListener('click', () => closeTop()));
  }
  results?.addEventListener('click', e => {
    const a = e.target.closest('a[data-partial]');
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    loadResults(a.href);
  });
  addEventListener('popstate', () => { if (results) loadResults(location.href, false); });

  function applyView() {
    if (!results) return;
    const view = store.get('rx_vista', 'grid');
    results.classList.toggle('list-view', view === 'list');
    $$('[data-view]', results).forEach(b => b.setAttribute('aria-pressed', b.dataset.view === view ? 'true' : 'false'));
  }
  results?.addEventListener('click', e => {
    const b = e.target.closest('[data-view]');
    if (!b) return;
    store.set('rx_vista', b.dataset.view);
    applyView();
  });
  applyView();

  /* ---------- Ficha: galería, zoom, cantidad y copiar ---------- */
  const mainImg = $('[data-main-img]');
  $$('[data-thumb]').forEach(btn => btn.addEventListener('click', () => {
    if (!mainImg || mainImg.getAttribute('src') === btn.dataset.thumb) return;
    $$('[data-thumb]').forEach(b => b.setAttribute('aria-current', b === btn ? 'true' : 'false'));
    const swap = () => {
      mainImg.addEventListener('load', () => mainImg.classList.remove('fading'), { once: true });
      mainImg.src = btn.dataset.thumb;
    };
    if (reduced.matches) { mainImg.src = btn.dataset.thumb; return; }
    mainImg.classList.add('fading');
    setTimeout(swap, 180);
  }));
  $$('.zoom').forEach(z => z.addEventListener('mousemove', e => {
    const r = z.getBoundingClientRect();
    z.style.setProperty('--zx', ((e.clientX - r.left) / r.width * 100).toFixed(1) + '%');
    z.style.setProperty('--zy', ((e.clientY - r.top) / r.height * 100).toFixed(1) + '%');
  }));
  $$('[data-qty]').forEach(q => {
    const input = $('input', q);
    $$('[data-step]', q).forEach(b => b.addEventListener('click', () => {
      input.value = Math.max(1, Math.min(99, (+input.value || 1) + +b.dataset.step));
    }));
    input.addEventListener('change', () => { input.value = Math.max(1, Math.min(99, +input.value || 1)); });
  });
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-copy]');
    if (!b) return;
    try { await navigator.clipboard.writeText(b.dataset.copy); toast('Copiado: ' + b.dataset.copy); }
    catch { toast('No se pudo copiar', { icon: 'i-info' }); }
  });

  /* ---------- Compra en pasos ---------- */
  const checkout = $('[data-checkout]');
  if (checkout) {
    const steps = $$('.checkout-step', checkout);
    const marks = $$('[data-stepper] li');
    let current = 0;
    const show = i => {
      current = i;
      steps.forEach((s, j) => { s.hidden = j !== i; });
      marks.forEach((m, j) => { m.classList.toggle('done', j < i); m.classList.toggle('current', j === i); });
      const top = checkout.getBoundingClientRect().top + scrollY - 140;
      if (scrollY > top) scrollTo({ top, behavior: reduced.matches ? 'auto' : 'smooth' });
      $('input:not([type=hidden]), select, textarea', steps[i])?.focus({ preventScroll: true });
    };
    const message = f => {
      if (f.validity.valueMissing) return f.dataset.msg || 'Este dato es necesario.';
      if (f.validity.patternMismatch || f.validity.typeMismatch || f.validity.tooShort) return f.dataset.msg || 'Revisa este dato.';
      return '';
    };
    const setError = (f, text) => {
      const box = document.getElementById('e-' + f.name);
      f.setAttribute('aria-invalid', text ? 'true' : 'false');
      if (box) f.setAttribute('aria-describedby', box.id);
      if (!box || box.dataset.text === text) return;
      box.dataset.text = text;
      box.replaceChildren(...(text ? [svgUse('i-alert'), text] : []));
      if (text && !reduced.matches) { box.classList.add('enter'); requestAnimationFrame(() => requestAnimationFrame(() => box.classList.remove('enter'))); }
    };
    const fieldsOf = step => $$('input, select, textarea', step).filter(f => f.name && f.type !== 'hidden' && !f.disabled && f.offsetParent !== null);
    const validate = step => {
      let first = null;
      fieldsOf(step).forEach(f => { const m = message(f); setError(f, m); if (m && !first) first = f; });
      if (first) first.focus();
      return !first;
    };
    checkout.addEventListener('focusout', e => {
      const f = e.target;
      if (f.name && f.dataset.touched !== undefined) setError(f, message(f));
    });
    checkout.addEventListener('input', e => {
      const f = e.target;
      f.dataset.touched = '';
      if (f.getAttribute('aria-invalid') === 'true') setError(f, message(f));
    });
    $$('[data-next]', checkout).forEach(b => b.addEventListener('click', () => { if (validate(steps[current])) show(current + 1); }));
    $$('[data-prev]', checkout).forEach(b => b.addEventListener('click', () => show(current - 1)));

    // Campos que dependen de otras elecciones.
    const toggleDeps = () => {
      $$('[data-show-if]', checkout).forEach(box => {
        const [name, value] = box.dataset.showIf.split('=');
        const chosen = $(`[name="${name}"]:checked`, checkout);
        const on = chosen ? chosen.value === value : false;
        box.hidden = !on;
        $$('input, select, textarea', box).forEach(f => { f.disabled = !on; });
      });
      $$('[data-show-if-check]', checkout).forEach(box => {
        const on = !!document.getElementById(box.dataset.showIfCheck)?.checked;
        box.hidden = !on;
        $$('input', box).forEach(f => { f.disabled = !on; f.required = on && ['rfc', 'razon_social', 'cp_fiscal'].includes(f.name); });
      });
    };
    checkout.addEventListener('change', e => {
      toggleDeps();
      if (e.target.name === 'entrega') summary();
    });
    toggleDeps();

    const itemsField = $('[name="items"]', checkout);
    const sumBox = $('[data-checkout-summary]');
    async function summary() {
      const entrega = $('[name="entrega"]:checked', checkout)?.value || 'tienda';
      try {
        const data = await priceCart(entrega);
        const priced = data.lineas.filter(l => l.precio_cents != null);
        itemsField.value = JSON.stringify(priced.map(l => ({ sku: l.sku, cantidad: l.cantidad })));
        $('[data-checkout-empty]')?.toggleAttribute('hidden', priced.length > 0);
        checkout.toggleAttribute('hidden', !priced.length);
        if (sumBox) {
          const list = $('[data-checkout-lines]', sumBox);
          list.replaceChildren(...priced.map(l => el('div', { class: 'sum-row' },
            el('span', {}, l.cantidad + ' × ' + l.nombre, l.origen === 'pedido' ? el('small', { class: 'muted', style: 'display:block', text: 'Sobre pedido' }) : null),
            el('span', { text: l.total }))));
          fillSums(sumBox, data);
          const ship = $('[data-ship-row]', sumBox);
          if (ship) ship.hidden = !data.envio_cents;
        }
      } catch { /* conserva el resumen anterior */ }
    }
    summary();
    checkout.addEventListener('submit', e => {
      if (!validate(steps[current])) { e.preventDefault(); return; }
      const btn = $('[type="submit"]', checkout);
      if (btn.dataset.sent) { e.preventDefault(); return; }
      btn.dataset.sent = '1';
      btn.setAttribute('aria-disabled', 'true');
      $('.lbl', btn)?.replaceChildren('Enviando pedido…');
    });
    // Si el servidor devolvió errores, abre el paso que los tiene.
    const firstErr = $$('.err', checkout).find(x => x.textContent.trim());
    const errStep = firstErr ? steps.findIndex(s => s.contains(firstErr)) : -1;
    show(errStep > 0 ? errStep : 0);
    if (location.search.includes('vaciar=1')) cart.save([]);
  }
  // Pedido confirmado: vacía el carrito.
  if ($('[data-order-placed]')) cart.save([]);

  // Envío de formularios: evita el doble clic.
  $$('form[data-once]').forEach(f => f.addEventListener('submit', e => {
    const b = $('[type="submit"]', f);
    if (b?.dataset.sent) { e.preventDefault(); return; }
    if (b) { b.dataset.sent = '1'; b.setAttribute('aria-disabled', 'true'); }
  }));

  /* ---------- Vitrina animada del inicio ---------- */
  const show = $('[data-showcase]');
  if (show) {
    const slides = $$('[data-slide]', show);
    const dots = $$('[data-dot]');
    const tag = $('[data-showcase-tag]', show);
    const tagLbl = $('.lbl', tag);
    const callouts = $$('.callout', show);
    let i = 0, timer = null, paused = false;
    const go = n => {
      if (n === i) return;
      const prev = slides[i];
      prev.classList.remove('on');
      prev.classList.add('off');
      prev.setAttribute('aria-hidden', 'true');
      setTimeout(() => prev.classList.remove('off'), 300);
      i = (n + slides.length) % slides.length;
      const next = slides[i];
      next.classList.add('on');
      next.setAttribute('aria-hidden', 'false');
      dots.forEach((d, j) => d.setAttribute('aria-current', j === i ? 'true' : 'false'));
      tag.classList.add('swap');
      setTimeout(() => { tagLbl.textContent = next.dataset.name; tag.href = next.dataset.href; tag.classList.remove('swap'); }, 180);
      const c = callouts[i % callouts.length];
      if (c) { c.classList.add('hide'); setTimeout(() => c.classList.remove('hide'), 650); }
    };
    const interval = () => (reduced.matches ? 6000 : 3200);
    const run = () => { clearInterval(timer); if (!paused && !document.hidden) timer = setInterval(() => go(i + 1), interval()); };
    show.addEventListener('mouseenter', () => { paused = true; run(); });
    show.addEventListener('mouseleave', () => { paused = false; run(); });
    show.addEventListener('focusin', () => { paused = true; run(); });
    show.addEventListener('focusout', () => { paused = false; run(); });
    document.addEventListener('visibilitychange', run);
    dots.forEach(d => d.addEventListener('click', () => { go(+d.dataset.dot); run(); }));
    // Las etiquetas aparecen una tras otra al cargar.
    if (!reduced.matches) {
      callouts.forEach((c, j) => { c.classList.add('hide'); setTimeout(() => c.classList.remove('hide'), 500 + j * 220); });
    }
    run();
  }

  /* ---------- Aparición al entrar en pantalla (una sola vez) ---------- */
  const reveals = $$('[data-reveal]');
  if (reveals.length) {
    if (!('IntersectionObserver' in window) || reduced.matches) reveals.forEach(r => r.classList.add('visible'));
    else {
      const io = new IntersectionObserver(entries => entries.forEach(en => {
        if (en.isIntersecting) { en.target.classList.add('visible'); io.unobserve(en.target); }
      }), { rootMargin: '0px 0px -12% 0px' });
      reveals.forEach(r => io.observe(r));
    }
  }


  /* ---------- Catálogos de fabricantes con cotización al momento ---------- */
  const catCache = new Map();
  function catalogCard(r, icons) {
    const icon = icons[r.categoria] || 'p-oilfilter';
    const media = r.imagen
      ? el('div', { class: 'media' }, el('img', { src: r.imagen, alt: (r.nombre + ' ' + r.codigo).trim(), loading: 'lazy', decoding: 'async', width: 500, height: 500, 'data-fallback': icon }))
      : el('div', { class: 'media noimg' }, partSvg(icon), el('span', { text: 'Foto no disponible' }));
    const apps = r.aplicaciones.length ? el('ul', { class: 'ext-apps' }, r.aplicaciones.slice(0, 2).map(a => el('li', { text: a }))) : null;
    const foot = el('div', { class: 'foot' });
    const quoteCard = (precio, llegada) => el('div', { class: 'quote-card' },
      el('span', { class: 'price', text: precio }, el('small', { text: 'IVA incluido' })),
      el('span', { class: 'avail disponible' }, svgUse('i-clock'), llegada));
    const pedir = r.url_tienda
      ? el('a', { class: 'btn btn-primary', href: r.url_tienda, text: 'Ver en la tienda' })
      : el('a', { class: 'btn ' + (r.precio ? 'btn-primary' : 'btn-secondary'), href: r.url_pedir, text: r.precio ? 'Pedir esta pieza' : 'Pedir precio' });
    if (r.precio) {
      foot.append(quoteCard(r.precio, r.llegada), pedir);
    } else if (r.consultable) {
      const note = el('span', { class: 'price-tbd', text: 'Precio al momento disponible' });
      const ask = el('button', { class: 'btn btn-primary', type: 'button', text: 'Ver precio ahora' });
      ask.addEventListener('click', () => livePrice(r.codigo, note, ask, pedir, quoteCard));
      foot.append(note, ask, pedir);
    } else {
      foot.append(el('span', { class: 'price-tbd', text: 'Te damos el precio por WhatsApp o llamada' }), pedir);
    }
    return el('article', { class: 'card ext-card' }, media,
      el('div', { class: 'body' },
        el('div', {}, r.marca ? el('span', { class: 'brand', text: r.marca }) : null,
          el('span', { class: 'pname', text: r.nombre }),
          el('span', { class: 'pn' }, el('span', { title: 'Número de parte', text: r.codigo })), apps),
        foot));
  }
  /* Mensajes que cambian mientras se espera: el cliente ve que algo está pasando. */
  function cycleText(node, texts, every) {
    let i = 0;
    const id = setInterval(() => {
      i = Math.min(i + 1, texts.length - 1);
      if (reduced.matches) { node.textContent = texts[i]; return; }
      node.classList.add('swap');
      setTimeout(() => { node.textContent = texts[i]; node.classList.remove('swap'); }, 200);
      if (i === texts.length - 1) clearInterval(id);
    }, every);
    return () => clearInterval(id);
  }

  /* Pide a la tienda el precio de ese número y espera la respuesta (hasta ~3 minutos). */
  async function livePrice(code, note, ask, pedir, quoteCard) {
    const csrf = document.body.dataset.csrf || '';
    const steps = ['Consultando proveedores', 'Revisando existencia', 'Calculando tu precio'];
    const items = steps.map((t, i) => el('li', { class: i === 0 ? 'on' : '', text: t }));
    const box = el('div', { class: 'quote-loading', role: 'status' }, el('span', { class: 'bar', 'aria-hidden': 'true' }, el('i')),
      el('ol', {}, items), el('small', { text: 'Puede tardar hasta un minuto. Puedes seguir viendo otras piezas.' }));
    note.replaceWith(box);
    ask.remove();
    // Avance aproximado de los pasos (el robot no informa en qué paso va).
    const timers = [9000, 22000].map((ms, i) => setTimeout(() => {
      items[i].className = 'ok';
      items[i + 1].className = 'on';
    }, ms));
    const finish = data => {
      timers.forEach(clearTimeout);
      if (data.estado === 'listo') {
        const card = quoteCard(data.precio, data.llegada);
        card.classList.add('enter');
        box.replaceWith(card);
        pedir.className = 'btn btn-primary';
        pedir.textContent = 'Pedir esta pieza';
        return;
      }
      box.replaceWith(el('span', { class: 'price-tbd', role: 'status', text: data.estado === 'limite'
        ? 'Ya pediste varios precios. Pídelo con el botón y te respondemos.'
        : 'No lo tenemos al momento. Pídelo y te damos precio por WhatsApp o llamada.' }));
    };
    let data;
    try {
      const r = await fetch('/api/precio-al-momento', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf }, body: JSON.stringify({ codigo: code }) });
      data = await r.json();
    } catch { data = { estado: 'error' }; }
    const started = Date.now();
    while (data.estado === 'consultando' && Date.now() - started < 200000) {
      await new Promise(res => setTimeout(res, 4000));
      try { data = await (await fetch('/api/precio-al-momento?codigo=' + encodeURIComponent(code))).json(); } catch { /* reintenta */ }
    }
    finish(data);
  }
  async function loadCatalogs() {
    const box = $('[data-catalogos]');
    if (!box) return;
    const grid = $('.ext-grid', box), wait = $('.ext-loading', box), none = $('.ext-none', box);
    let icons = {};
    try { icons = JSON.parse(box.dataset.iconos || '{}'); } catch { /* sin íconos */ }
    const params = new URLSearchParams({ q: box.dataset.catalogos });
    if (box.dataset.vehiculo) params.set('vehiculo', box.dataset.vehiculo);
    const key = params.toString();
    const msg = $('[data-loader-msg]', box);
    const stop = msg ? cycleText(msg, ['Revisando catálogos de fabricantes…', 'Buscando por número de parte y aplicación…',
      'Juntando fotos y aplicaciones…', 'Ya casi…'], 2800) : () => {};
    try {
      if (!catCache.has(key)) catCache.set(key, fetch('/api/catalogos?' + key).then(r => { if (!r.ok) throw new Error(); return r.json(); }));
      const data = await catCache.get(key);
      stop();
      wait.hidden = true;
      if (!data.rows.length) { none.hidden = false; return; }
      grid.replaceChildren(...data.rows.map(r => catalogCard(r, icons)));
      grid.classList.add('stagger');
      grid.hidden = false;
    } catch {
      stop();
      catCache.delete(key);
      wait.hidden = true;
      none.hidden = false;
    }
  }
  loadCatalogs();

  /* ---------- Tecla ESC: cierra solo la capa de arriba ---------- */
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || e.defaultPrevented) return;
    if (modal?.open) return; // el diálogo nativo se cierra solo
    const menu = $('.menu.open');
    if (menu) { menu.classList.remove('open'); $(`[aria-controls="${menu.id}"]`)?.focus(); return; }
    if (closeTop()) e.preventDefault();
  });

  updateCount();
  if (cartPage) refreshCartPage();
  addEventListener('storage', e => { if (e.key === CART_KEY) { updateCount(); if (cartPage) refreshCartPage(); } });
})();
