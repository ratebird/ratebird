/* Ratebird: "check your other bills" (estimated savings on the bills you aren't looking at)
   and the prompt that greets people when they come back after tapping Switch or Check your address.
   Used by index.html, gas.html and internet.html. Everything runs in the browser; the only data
   it reads is what this device already saved (ZIP, utility, rate, usage, internet price and speed). */
(function () {
  const LS = {
    get(k) { try { return JSON.parse(localStorage.getItem(k) || 'null') } catch (_) { return null } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)) } catch (_) {} },
    del(k) { try { localStorage.removeItem(k) } catch (_) {} },
    raw(k) { try { return localStorage.getItem(k) || '' } catch (_) { return '' } }
  };
  const cache = {};
  const J = u => cache[u] || (cache[u] = fetch(u).then(r => r.ok ? r.json() : null).catch(() => null));
  const esc = v => String(v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const money = n => '$' + Math.round(n).toLocaleString('en-US');
  const USE = { electric: 900, gas: 70 };
  const NAME = { electric: 'Electric', gas: 'Gas', internet: 'Internet' };
  const HREF = { electric: './', gas: 'gas.html', internet: 'internet.html' };
  const zip = () => { const z = LS.raw('rbZip'); return /^\d{5}$/.test(z) ? z : '' };
  // Same reading of a typed rate as the rate check: 13.9 means 13.9 cents.
  const rateOf = (cat, v) => { let r = parseFloat(String(v || '').replace(/[^0-9.]/g, '')); if (!(r > 0)) return 0; if (r > 2) r /= cat === 'electric' ? 100 : 10; return r };

  // Electric or gas: the lowest fixed offer (6+ months, no teaser, no monthly fee, not gas+electric only)
  // against the rate the person typed, or the utility's standard price, at their usage or a typical one.
  async function energy(cat) {
    const D = await J('data.json'); if (!D) return null;
    const st = LS.get('rbState') || {}, L = D.utilities.filter(u => u.cat === cat), z = zip();
    let i = st.SEL && st.SEL[cat], typed = st.RATE && st.RATE[cat];
    if (z) {
      const Z = await J('zips.json'), n = Z && Z[z] ? (Z[z][cat === 'electric' ? 'e' : 'g'] || []) : null;
      if (n) {
        const idx = n.map(x => L.findIndex(u => u.name === x)).filter(x => x >= 0);
        if (!idx.length) return { cat, none: true };
        if (!idx.includes(i)) { i = idx[0]; typed = '' }
      }
    } else if (cat === 'gas' && i == null) return { cat };
    const u = L[i == null ? 0 : i]; if (!u) return { cat };
    const rate = rateOf(cat, typed), base = rate || u.def, use = parseFloat(st.USE && st.USE[cat]) || USE[cat];
    // Same pick as the main page: "Best for most people" (fixed 12+ months, no fees), else the lowest fixed 6+ months.
    const ok = o => /fixed/i.test(o.t) && !o.intro && !o.fee && !o.bundle && o.p < base, by = (a, b) => a.p - b.p;
    const best = u.offers.filter(o => ok(o) && (o.term || 0) >= 12 && !o.etf).sort(by)[0] || u.offers.filter(o => ok(o) && (o.term || 0) >= 6).sort(by)[0];
    const mo = best ? (best.term < 12 ? best.term : 12) : 12;
    return { cat, util: u.name.replace(/ \(.*\)/, ''), save: best ? (base - best.p) * use * mo : 0, span: mo < 12 ? `over ${mo} months` : 'a year', has: !!rate, use, unit: u.unit, sure: i != null || !!z };
  }

  // Internet: the plan with the lowest average monthly price over 2 years (first-year price, then the
  // regular price where we know it) from providers that cover at least half the homes in the ZIP.
  // No '$X after' in the note but the price rises after the first year: the 2-year cost is unknown, so skip the plan (as internet.html does).
  const after = p => { const m = /(?:about )?\$(\d+(?:\.\d+)?) after/i.exec(p.note || ''); if (m) return +m[1]; return /after 12 months/i.test(p.warn || '') ? NaN : p.price };
  const avg2 = p => (p.price * 12 + after(p) * 12) / 24;
  async function internet() {
    const z = zip(); if (!z) return { cat: 'internet' };
    const [P, Z] = await Promise.all([J('internet.json'), J('isp_zips.json')]);
    const zd = Z && Z.zips && Z.zips[z]; if (!P || !zd) return { cat: 'internet' };
    const net = LS.get('rbNet') || {}, pay = parseFloat(net.pay) || 0, spd = parseFloat(net.spd) || 0;
    let best = null;
    for (const [brand, tech, down, share] of zd.p) {
      if (share < 0.5) continue;
      const pr = P.providers.find(p => p.match.some(m => brand.toLowerCase().includes(m))); if (!pr) continue;
      for (const pl of pr.plans) {
        if (pl.kind && pl.kind !== tech && !(pr.kind === '5G home' && tech === 'Fixed wireless')) continue;
        if (pl.down > down || pl.down < spd) continue;
        const a = avg2(pl); if (isNaN(a)) continue; if (!best || a < best.a) best = { a, pr: pr.name, plan: pl.name.startsWith(pr.name) ? pl.name.slice(pr.name.length).trim() : pl.name, down: pl.down };
      }
    }
    if (!best) return { cat: 'internet' };
    return { cat: 'internet', best, pay, spd, save: pay ? (pay - best.a) * 12 : 0, zip: z };
  }

  const est = c => c === 'internet' ? internet() : energy(c);
  function line(e) {
    if (!e) return 'See what you could save.';
    if (e.cat === 'internet') {
      if (!e.best) return 'See who serves your ZIP and what it costs.';
      const p = `${esc(e.best.pr)} ${esc(e.best.plan)} averages about ${money(e.best.a)}/mo over 2 years in ${esc(e.zip)}`;
      return e.save >= 60 ? `Could save about <b>${money(e.save)} a year</b>. <span class="small">Estimate: ${p}, vs the ${money(e.pay)} you pay, if it's offered at your address.</span>`
        : e.pay ? `No plan we list here averages much less than the ${money(e.pay)} you pay. <span class="small">${p}.</span>` : `Plans from about <b>${money(e.best.a)}/mo</b>. <span class="small">Estimate: ${p}, if it's offered at your address. Add what you pay to see your savings.</span>`;
    }
    if (e.none) return 'Your ZIP gets it from a city utility or co-op, so there are no supplier offers to compare.';
    if (!e.util) return 'Pick your utility to see what you could save.';
    const how = `best fixed offer vs ${e.has ? 'your rate' : `${esc(e.util)}'s standard price`}, at ${Math.round(e.use).toLocaleString('en-US')} ${esc(e.unit)} a month`;
    return e.save >= 12 ? `${e.sure ? '' : `${esc(e.util)}: `}Could save about <b>${money(e.save)} ${e.span}</b>. <span class="small">Estimate: ${how}.</span>`
      : `No fixed offer beats ${e.has ? 'your rate' : 'the standard price'} by much right now. <span class="small">We can watch it for you.</span>`;
  }
  async function cards(skip) {
    const cats = ['electric', 'gas', 'internet'].filter(c => !skip.includes(c));
    const es = await Promise.all(cats.map(est));
    return cats.map((c, k) => `<a class="nxc" href="${HREF[c]}" data-nx="${c}"><b class="nxt">${NAME[c]}${es[k] && es[k].util ? ` <span class="small">${esc(es[k].util)}</span>` : ''}</b><span class="nxl">${line(es[k])}</span><span class="nxg">Check ${NAME[c].toLowerCase()} &rarr;</span></a>`).join('');
  }

  // "Check your other bills" strip under the answer on each page.
  async function strip(el, cur) {
    if (!el) return;
    el.innerHTML = `<h2 class="nxh">Check your other bills</h2><div class="nxw">${await cards([cur])}</div>`;
  }

  // Remember the offer someone opened, so we can greet them when they come back to this tab.
  document.addEventListener('click', e => {
    const a = e.target.closest('a.go[data-sw]'); if (!a) return;
    const cat = document.body.dataset.cat || 'electric';
    LS.set('rbSw', { cat, s: a.dataset.sw, term: +a.dataset.term || 0, at: Date.now() });
  }, true);

  let open = false;
  async function greet() {
    const sw = LS.get('rbSw'); if (!sw || open) return;
    const age = Date.now() - sw.at; if (age < 4000 || age > 3 * 3600e3) { if (age > 3 * 3600e3) LS.del('rbSw'); return }
    LS.del('rbSw'); open = true;
    const done = LS.get('rbDone') || []; if (!done.includes(sw.cat)) done.push(sw.cat); LS.set('rbDone', done);
    let end = '';
    if (sw.cat !== 'internet' && sw.term >= 2) { const d = new Date(); d.setMonth(d.getMonth() + sw.term); end = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') }
    const endTxt = end ? new Date(end + '-15').toLocaleString('en-US', { month: 'long', year: 'numeric' }) : '';
    const w = document.createElement('div'); w.className = 'nx'; w.innerHTML =
      `<div class="nxs" data-nxclose></div><section class="nxp" role="dialog" aria-modal="true" aria-labelledby="nxH" tabindex="-1">
      <button type="button" class="nxx" data-nxclose aria-label="Close">&times;</button>
      <h2 id="nxH">Signed up with ${esc(sw.s)}?</h2>
      <p>Nice work. While you're at it, here's what your other bills could save.</p>
      ${sw.cat === 'internet' ? '<button type="button" class="abtn nxr" data-nxrem="internet">Remind me before my promo price ends</button>'
        : end ? `<button type="button" class="abtn nxr" data-nxrem="${sw.cat}" data-end="${end}">Remind me before it ends (${endTxt})</button>` : ''}
      <div class="nxw">${await cards(done)}</div>
      <p class="small">Didn't sign up? <button type="button" class="lnk" data-nxclose>Back to the offers</button></p></section>`;
    document.body.appendChild(w); w.querySelector('.nxp').focus();
    const gc = window.goatcounter; if (gc && gc.count) gc.count({ path: 'cross-sell-shown/' + sw.cat, title: 'After-switch prompt shown', event: true });
  }
  document.addEventListener('click', e => {
    if (e.target.closest('[data-nxclose]')) { const w = document.querySelector('.nx'); if (w) w.remove(); open = false; return }
    const r = e.target.closest('[data-nxrem]');
    if (r) {
      const c = r.dataset.nxrem, w = document.querySelector('.nx'); if (w) w.remove(); open = false;
      if (window.RBRemind && c !== 'internet') window.RBRemind(c, r.dataset.end);
      else { LS.set('rbRemind', { cat: c, end: r.dataset.end || '' }); location.href = './#alerts-internet' }
      return;
    }
    const n = e.target.closest('[data-nx]'), gc = window.goatcounter;
    if (n && gc && gc.count) gc.count({ path: 'cross-sell/' + n.dataset.nx, title: 'Check other bill', event: true });
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && open) { const w = document.querySelector('.nx'); if (w) w.remove(); open = false } });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') greet() });
  addEventListener('focus', greet);
  addEventListener('pageshow', () => setTimeout(greet, 300));

  // Phones: show a compare table as swipeable cards, one per offer, with "1 of 4" and arrows.
  function cardify(tab) {
    if (!tab) return;
    const sc = tab.closest('.cscroll') || tab.parentNode;
    let box = sc.nextElementSibling && sc.nextElementSibling.classList.contains('ccw') ? sc.nextElementSibling : null;
    if (!box) { box = document.createElement('div'); box.className = 'ccw'; box.innerHTML = '<div class="ccards" tabindex="0" aria-label="Compared offers, swipe sideways"></div><div class="ccnav"><button type="button" class="ccp" aria-label="Previous">&larr;</button><span class="ccn" aria-live="polite"></span><button type="button" class="ccx" aria-label="Next">&rarr;</button></div>'; sc.after(box);
      const row = box.querySelector('.ccards'), go = d => { const w = row.firstElementChild ? row.firstElementChild.offsetWidth + 12 : row.clientWidth; row.scrollBy({ left: d * w, behavior: 'smooth' }) };
      box.querySelector('.ccp').onclick = () => go(-1); box.querySelector('.ccx').onclick = () => go(1);
      row.addEventListener('scroll', () => upd(box), { passive: true });
      row.addEventListener('keydown', e => { if (e.key === 'ArrowRight') go(1); if (e.key === 'ArrowLeft') go(-1) }); }
    const head = tab.tHead && tab.tHead.rows[0], body = tab.tBodies[0];
    if (!head || !body || sc.hidden) { box.hidden = true; return }
    box.hidden = false;
    const n = head.cells.length - 1, rows = [...body.rows];
    box.querySelector('.ccards').innerHTML = Array.from({ length: n }, (_, j) => `<article class="ccard${head.cells[j + 1].classList.contains('you') ? ' you' : ''}"><div class="cch">${head.cells[j + 1].innerHTML}</div><dl>${rows.map(r => `<dt>${r.cells[0].textContent}</dt><dd>${r.cells[j + 1] ? r.cells[j + 1].innerHTML : ''}</dd>`).join('')}</dl></article>`).join('');
    const row = box.querySelector('.ccards'), was = +box.dataset.n || 0; box.dataset.n = n;
    row.scrollLeft = n > was && was ? row.scrollWidth : 0; upd(box);
  }
  function upd(box) { const row = box.querySelector('.ccards'), c = row.children.length; if (!c) return; const w = row.firstElementChild.offsetWidth + 12, i = Math.min(c - 1, Math.round(row.scrollLeft / w)); box.querySelector('.ccn').textContent = `${i + 1} of ${c}`; box.querySelector('.ccp').disabled = i === 0; box.querySelector('.ccx').disabled = i >= c - 1 }

  window.RBNext = { strip, est, cardify };
})();
