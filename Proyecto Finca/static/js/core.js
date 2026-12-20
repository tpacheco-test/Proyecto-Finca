// Utilidades compartidas: API con CSRF, formato, avisos y calendario.
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
export const money = n => '$' + Number(n).toLocaleString('es-AR', {maximumFractionDigits: 2});
export const dmy = s => String(s).slice(0, 10).split('-').reverse().join('/');
export const iso = d => [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(n => String(n).padStart(2, '0')).join('-');
export const parse = s => new Date(String(s).slice(0, 10) + 'T12:00:00');
export const addDays = (s, n) => { const d = parse(s); d.setDate(d.getDate() + n); return iso(d); };
export const longDate = s => parse(s).toLocaleDateString('es-AR', {weekday: 'long', day: 'numeric', month: 'long'});
export const STATUS = {pendiente: 'Pendiente de confirmación', confirmada: 'Confirmada', cancelada: 'Cancelada'};
export const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');

export const S = {csrf: '', user: null, admin: false};

export async function initSession() {
  Object.assign(S, await api('/api/session'));
  return S;
}

export async function api(url, body, method, retried) {
  let r;
  const opts = body === undefined ? {credentials: 'same-origin'} : {
    method: method || 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/json', 'X-CSRF': S.csrf}, body: JSON.stringify(body)};
  try { r = await fetch(url, opts); }
  catch { throw Object.assign(new Error('No se pudo conectar. Revisá tu conexión a internet.'), {status: 0}); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 403 && j.code === 'csrf' && !retried && body !== undefined) {
      await initSession();               // la sesión expiró: se renueva el token y se reintenta una vez
      return api(url, body, method, true);
    }
    throw Object.assign(new Error(j.error || 'No se pudo completar la operación.'), {status: r.status, code: j.code});
  }
  return j;
}

let toastTimer;
export function toast(text, bad) {
  const t = $('#toast');
  if (!t) return;
  t.textContent = text;
  t.className = 'toast on' + (bad ? ' bad' : '');
  const host = document.querySelector('dialog[open]') || document.body;
  if (t.parentElement !== host) host.append(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = 'toast' + (bad ? ' bad' : ''); }, 4800);
}

/** Envuelve un manejador asíncrono: desactiva el botón, muestra carga y errores. */
export const run = (fn, onError) => async e => {
  e?.preventDefault?.();
  const b = e?.submitter || (e?.currentTarget?.tagName === 'BUTTON' ? e.currentTarget : null);
  const label = b?.innerHTML;
  if (b) { b.disabled = true; b.setAttribute('aria-busy', 'true'); b.innerHTML = '<span class="spin" aria-hidden="true"></span>' + label; }
  try { await fn(e); }
  catch (x) { onError ? onError(x) : toast(x.message, true); }
  finally { if (b && b.isConnected) { b.disabled = false; b.removeAttribute('aria-busy'); b.innerHTML = label; } }
};

export function summaryHTML(q) {
  return `<dl class="summary">
    <dt>Noches</dt><dd>${q.nights}</dd>
    <dt>Precio por noche</dt><dd>${money(q.price)}</dd>
    <dt class="total">Precio total</dt><dd class="total">${money(q.total)}</dd>
    <dt>Seña 30 % para reservar</dt><dd class="em">${money(q.deposit)}</dd>
    <dt>Saldo 70 % el día del ingreso</dt><dd>${money(q.balance)}</dd></dl>`;
}

export function peopleOptions(sel, value = 2) {
  sel.innerHTML = [1, 2, 3, 4, 5, 6, 7, 8, 9].map(n => `<option value="${n}"${n == value ? ' selected' : ''}>${n} ${n == 1 ? 'persona' : 'personas'}</option>`).join('');
}

export function passwordToggle(root = document) {
  $$('.pw-toggle', root).forEach(b => b.addEventListener('click', () => {
    const i = b.parentElement.querySelector('input');
    const show = i.type === 'password';
    i.type = show ? 'text' : 'password';
    b.textContent = show ? 'Ocultar' : 'Mostrar';
    b.setAttribute('aria-pressed', show);
  }));
}

/**
 * Calendario mensual accesible.
 * opts: {months, min, max, dayState(k) -> {cls, disabled, label, note}, onPick(k)}
 */
export class Calendar {
  constructor(el, opts) {
    this.el = el; this.o = opts; this.months = opts.months || 1;
    const t = parse(opts.start || iso(new Date()));
    this.cur = new Date(t.getFullYear(), t.getMonth(), 1, 12);
    el.addEventListener('click', e => {
      const b = e.target.closest('button'); if (!b || !el.contains(b)) return;
      if (b.dataset.go) { this.shift(+b.dataset.go); this.render(); this.focusFirst(); }
      else if (b.dataset.day) this.o.onPick(b.dataset.day);
    });
    el.addEventListener('keydown', e => {
      const b = e.target.closest('[data-day]'); if (!b) return;
      const step = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7}[e.key]; if (!step) return;
      e.preventDefault();
      const k = addDays(b.dataset.day, step);
      let n = el.querySelector(`[data-day="${k}"]`);
      if (!n) { this.shift(step > 0 ? 1 : -1); this.render(); n = el.querySelector(`[data-day="${k}"]`); }
      n?.focus();
    });
  }
  shift(n) {
    this.cur.setMonth(this.cur.getMonth() + n);
    if (this.o.min) { const m = parse(this.o.min); const lo = new Date(m.getFullYear(), m.getMonth(), 1, 12); if (this.cur < lo) this.cur = lo; }
  }
  focusFirst() { this.el.querySelector('.cal-nav[data-go="1"]')?.focus(); }
  setMonths(n) { if (n !== this.months) { this.months = n; this.render(); } }
  show(k) { const d = parse(k); this.cur = new Date(d.getFullYear(), d.getMonth(), 1, 12); this.render(); }
  render() {
    const months = [];
    for (let i = 0; i < this.months; i++) months.push(new Date(this.cur.getFullYear(), this.cur.getMonth() + i, 1, 12));
    const lo = this.o.min && parse(this.o.min);
    const atMin = lo && this.cur.getFullYear() * 12 + this.cur.getMonth() <= lo.getFullYear() * 12 + lo.getMonth();
    const name = d => d.toLocaleDateString('es-AR', {month: 'long', year: 'numeric'});
    let h = `<div class="cal-head"><button type="button" class="cal-nav" data-go="-1" aria-label="Mes anterior" ${atMin ? 'disabled' : ''}>
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M15 6l-6 6 6 6"/></svg></button>
      <span class="sr-only" aria-live="polite">${months.map(name).join(' y ')}</span>
      <button type="button" class="cal-nav" data-go="1" aria-label="Mes siguiente">
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M9 6l6 6-6 6"/></svg></button></div>
      <div class="cal-months">`;
    for (const m of months) {
      const y = m.getFullYear(), mo = m.getMonth();
      h += `<div class="cal-month"><p class="cal-title">${name(m)}</p><div class="cal-grid" role="group" aria-label="${name(m)}">`;
      h += ['lu', 'ma', 'mi', 'ju', 'vi', 'sá', 'do'].map((d, i) => `<abbr title="${['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo'][i]}">${d}</abbr>`).join('');
      h += '<span></span>'.repeat((new Date(y, mo, 1).getDay() + 6) % 7);
      const last = new Date(y, mo + 1, 0).getDate();
      for (let d = 1; d <= last; d++) {
        const k = iso(new Date(y, mo, d, 12)), st = this.o.dayState(k);
        h += `<button type="button" class="day ${st.cls}" data-day="${k}" ${st.disabled ? 'disabled' : ''} ${st.pressed ? 'aria-pressed="true"' : ''}
          aria-label="${longDate(k)}, ${esc(st.label)}">${st.note ? `<span>${d}<small>${esc(st.note)}</small></span>` : `<span>${d}</span>`}</button>`;
      }
      h += '</div></div>';
    }
    this.el.style.setProperty('--months', this.months);
    this.el.innerHTML = h + '</div>';
  }
}
