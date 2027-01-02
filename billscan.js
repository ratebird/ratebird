/* Ratebird bill reader.
 *
 * Reads a photo, screenshot or PDF of an Ohio electric or gas bill ON THE VISITOR'S DEVICE and
 * fills in the rate form. Nothing is uploaded: photos are read with Tesseract (WebAssembly) and
 * PDFs with pdf.js, both served from this site (vendor/). The visitor checks every number before
 * it is used.
 *
 * parseBill(text, suppliers) is pure and has no DOM use, so scripts/test_billscan.mjs can test it.
 */
(function (root) {
  'use strict';

  // ---------------------------------------------------------------- parsing
  const UTILS = [
    // [data.json name, category, pattern]
    ['Ohio Power (AEP Ohio)', 'electric', /\bAEP\s*Ohio\b|\bOhio\s*Power\s*(Company|Co\b)|aepohio\.com/i],
    ['Ohio Edison (FirstEnergy)', 'electric', /\bOhio\s*Edison\b/i],
    ['The Illuminating Company (FirstEnergy)', 'electric', /\bIlluminating\s*(Company|Co\b)|\bCEI\b/i],
    ['Toledo Edison (FirstEnergy)', 'electric', /\bToledo\s*Edison\b/i],
    ['Duke Energy Ohio', 'electric', /\bDuke\s*Energy\b/i],
    ['AES Ohio', 'electric', /\bAES\s*Ohio\b|\bDayton\s*Power\s*(and|&)\s*Light|aes-ohio\.com/i],
    ['Columbia Gas of Ohio', 'gas', /\bColumbia\s*Gas\b|columbiagasohio\.com/i],
    ['Enbridge Gas Ohio (formerly Dominion)', 'gas', /\bEnbridge\b|\bDominion\s*Energy\s*Ohio\b|\bEast\s*Ohio\s*Gas\b/i],
    ['Duke Energy Ohio (gas)', 'gas', /\bDuke\s*Energy\b/i],
    ['National Fuel (formerly CenterPoint)', 'gas', /\bNational\s*Fuel\b|\bCenter\s*Point\b|\bVectren\b/i],
  ];
  const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
  const SUPPLY_WORDS = /generation|supply|supplier|commodity|energy\s*charge|gas\s*cost|price\s*per|your\s*(price|rate)|fixed\s*(price|rate)|variable\s*(price|rate)|contract/i;
  const NOT_SUPPLY = /distribution|delivery|transmission|rider|tax|customer\s*charge|base\s*charge|kwh\s*tax|excise|infrastructure|demand\s*side|energy\s*efficiency|storm|reconcil|universal|grid|economic/i;

  const PTC_RE = /price\s*to\s*compare|standard\s*(choice|service)\s*offer|\bSCO\b|\bSSO\b/i;

  function clean(t) {
    return String(t || '')
      .replace(/\r/g, '')
      .replace(/[§S](?=\s?\d*\.\d)/g, '$')          // OCR reads $ as § or S before a number
      .replace(/(\d)\s*[,.]\s*(\d{3})(?=\s*(kwh|ccf|mcf|therms?)\b)/gi, '$1$2') // 1,024 kWh -> 1024
      .replace(/(\d) (\d{2,})(?=\s*(¢|cents?|per|\/))/g, '$1.$2') // 9 50¢ -> 9.50¢ (lost decimal point)
      .replace(/[ \t]+/g, ' ');
  }

  function lines(t) { return t.split('\n').map(s => s.trim()).filter(Boolean); }

  function findUtilities(t) {
    const kwh = /\bkwh\b/i.test(t), gasU = /\b(ccf|mcf|therms?)\b/i.test(t);
    const out = { electric: null, gas: null };
    for (const [name, cat, re] of UTILS) {
      if (!re.test(t) || out[cat]) continue;
      if (name.startsWith('Duke')) {            // one Duke name for both; decide by units on the bill
        if (cat === 'electric' && !kwh) continue;
        if (cat === 'gas' && !gasU) continue;
      }
      out[cat] = name;
    }
    // A FirstEnergy bill names its company; if only "FirstEnergy" shows, leave the choice to the visitor.
    return out;
  }

  // Price per unit in dollars from a matched number and its unit word.
  function toDollars(num, cents, unit) {
    let v = parseFloat(num);
    if (!isFinite(v)) return null;
    if (cents) v = v / 100;
    if (/mcf/i.test(unit)) v = v / 10;           // show per ccf, like the site
    if (/therm/i.test(unit)) v = v * 1.037;      // 1 ccf is about 1.037 therms
    return v;
  }

  const RANGE = { electric: [0.025, 0.40], gas: [0.12, 2.5] };
  // Usage in the site's unit: MCF x 10 = ccf; therms / 1.037 = ccf.
  function toUse(v, unit) { if (/mcf/i.test(unit)) v *= 10; if (/therm/i.test(unit)) v /= 1.037; return Math.round(v); }

  // A bill's own yearly total or monthly average beats one month's reading (a winter month is far above average).
  function avgUsage(L, cat) {
    const u = UNIT_RE[cat], t = L.join('\n'), [lo, hi] = cat === 'electric' ? [50, 6000] : [1, 600];
    const yr = t.match(new RegExp(`(?:total\\s*)?(?:annual|yearly|12[- ]month)\\s*(?:use|usage|consumption)\\s*:?[^\\d\\n]{0,12}(\\d{1,3}(?:,\\d{3})*(?:\\.\\d+)?)\\s*(${u})\\b`, 'i'));
    if (yr) { const v = toUse(parseFloat(yr[1].replace(/,/g, '')), yr[2]) / 12; if (v >= lo && v <= hi) return { v: Math.round(v), how: 'year' }; }
    const av = t.match(new RegExp(`(?:avg|average)\\.?\\s*(?:monthly\\s*)?(?:use|usage|consumption)\\s*:?[^\\d\\n]{0,12}(\\d{1,5}(?:\\.\\d+)?)\\s*(${u})\\b`, 'i'));
    if (av) { const v = toUse(parseFloat(av[1]), av[2]); if (v >= lo && v <= hi) return { v, how: 'average' }; }
    return null;
  }
  const UNIT_RE = { electric: 'kwh', gas: 'ccf|mcf|therms?' };

  function rateCandidates(L, cat) {
    const u = UNIT_RE[cat], out = [];
    const pats = [
      // 900 kWh @ $0.0950   /  900 kWh x .0950
      new RegExp(`(\\d{1,6}(?:\\.\\d+)?)\\s*(${u})\\s*(?:@|at|x|×|\\*)\\s*\\$?\\s*(\\d{0,2}\\.\\d{2,6})\\s*(¢|cents?)?`, 'i'),
      // $0.0950 per kWh  /  0.0950/kWh  /  9.50 cents per kWh  /  9.5¢/kWh
      new RegExp(`\\$?\\s*(\\d{0,2}\\.\\d{1,6})\\s*(¢|cents?)?\\s*(?:per|/|a)\\s*(${u})\\b`, 'i'),
      // Price to Compare ... is 10.19 cents  (unit may be missing)
      /(\d{0,2}\.\d{2,6})\s*(¢|cents?)\b/i,
    ];
    L.forEach((ln, i) => {
      const near = (L[i - 1] || '') + ' ' + ln + ' ' + (L[i + 1] || '');
      pats.forEach((re, k) => {
        const m = ln.match(re);
        if (!m) return;
        let num, cents, unit, usage = null;
        if (k === 0) { usage = toUse(+m[1], m[2]); unit = m[2]; num = m[3]; cents = !!m[4]; }
        else if (k === 1) { num = m[1]; cents = !!m[2]; unit = m[3]; }
        else { num = m[1]; cents = true; unit = cat === 'electric' ? 'kwh' : 'ccf'; if (!new RegExp(u, 'i').test(near) && !/price\s*to\s*compare/i.test(near)) return; }
        if (!cents && k !== 0 && parseFloat(num) >= 1 && cat === 'electric') cents = true; // "9.50 per kWh" means cents
        if (k === 0 && parseFloat(num) >= 1 && cat === 'electric') cents = true;
        const v = toDollars(num, cents, unit);
        const [lo, hi] = RANGE[cat];
        if (v == null || v < lo || v > hi) return;
        let score = 1;
        if (SUPPLY_WORDS.test(near)) score += 2;
        if (NOT_SUPPLY.test(ln)) score -= 3;
        if (PTC_RE.test(ln)) score -= 2;
        if (k === 0) score += 1;
        out.push({ v, usage, line: i, score, ptc: PTC_RE.test(ln), text: ln });
      });
    });
    return out;
  }

  function priceToCompare(L, cat) {
    for (let i = 0; i < L.length; i++) {
      const w = L.slice(i, i + 3).join(' ');
      if (!/price\s*to\s*compare|standard\s*(choice|service)\s*offer|\bSCO\b|\bSSO\b/i.test(L[i])) continue;
      const m = w.match(new RegExp(`\\$?\\s*(\\d{0,2}\\.\\d{2,6})\\s*(¢|cents?)?\\s*(?:per|/|a)?\\s*(${UNIT_RE[cat]})?`, 'i'));
      if (!m) continue;
      let cents = !!m[2];
      if (!cents && parseFloat(m[1]) >= 1 && cat === 'electric') cents = true;
      const v = toDollars(m[1], cents, m[3] || '');
      const [lo, hi] = RANGE[cat];
      if (v >= lo && v <= hi) return v;
    }
    return null;
  }

  function usage(L, cat) {
    const u = UNIT_RE[cat], best = [];
    L.forEach(ln => {
      const re = new RegExp(`(\\d{1,6}(?:\\.\\d+)?)\\s*(${u})\\b`, 'ig');
      let m;
      while ((m = re.exec(ln))) {
        const v = toUse(parseFloat(m[1]), m[2]);
        const [lo, hi] = cat === 'electric' ? [50, 6000] : [1, 600];
        if (v < lo || v > hi) continue;
        let score = 0;
        if (/usage|used|total|billed|consum|this\s*(month|period)|actual|metered/i.test(ln)) score += 3;
        if (/average|avg|last\s*year|previous|prior|per\s*day|daily/i.test(ln)) score -= 3;
        if (/@|×|\bx\b|per\s|\//i.test(ln.slice(m.index + m[0].length, m.index + m[0].length + 6))) score += 2; // "900 kWh @"
        best.push({ v: Math.round(v), score });
      }
    });
    if (!best.length) return null;
    best.sort((a, b) => b.score - a.score);
    return best[0].v;
  }

  function supplyDollars(L) {
    for (const ln of L) {
      if (!/total\s*(generation|supply|supplier|gas\s*supply|commodity)|(generation|supply|supplier)\s*charges?\s*total|charges\s*from\s/i.test(ln)) continue;
      const m = ln.match(/\$?\s*(\d{1,4}\.\d{2})\b(?!.*\d\.\d{2})/);
      if (m) return parseFloat(m[1]);
    }
    return null;
  }

  function norm(s) { return s.toLowerCase().replace(/[^a-z0-9& ]+/g, ' ').replace(/\s+/g, ' ').trim(); }
  const GENERIC = new Set(['energy', 'power', 'gas', 'electric', 'llc', 'inc', 'services', 'service', 'ohio', 'oh', 'the', 'and', '&', 'of', 'corp', 'company', 'holdings', 'marketing', 'east', 'home', 'choice', 'usa', 'nj', 'md', 'northeast', 'division', 'new']);

  function findSupplier(t, suppliers) {
    const T = ' ' + norm(t) + ' ';
    let best = null;
    for (const s of suppliers || []) {
      const words = norm(s.replace(/\(.*?\)/g, '')).split(' ');
      const key = words.filter(w => !GENERIC.has(w));
      if (!key.length) continue;
      const phrase = words.slice(0, Math.max(2, words.indexOf(key[0]) + 1)).join(' ');
      let hit = T.includes(' ' + phrase + ' ') ? 3 : 0;
      if (!hit && key.every(k => k.length >= 3 && T.includes(' ' + k + ' '))) hit = key.join('').length >= 5 ? 2 : 0;
      if (hit && (!best || hit > best.hit || (hit === best.hit && s.length > best.s.length))) best = { s, hit };
    }
    if (best) return best.s;
    // Labels in any case ("Supplier:", "SUPPLIER"), but the name itself must start with a capital letter.
    const re = /(?:generation|gas\s*supply|supply)\s*(?:service\s*)?(?:provided|supplied)\s*by:?\s*([A-Za-z][A-Za-z0-9&.' -]{2,40})|supplier:?\s*([A-Za-z][A-Za-z0-9&.' -]{2,40})/gi;
    for (const m of t.matchAll(re)) {
      const name = (m[1] || m[2]).trim().replace(/\s+(Account|Phone|Charges?).*$/i, '');
      if (/^[A-Z]/.test(name) && !/^(charges?|name|information|phone)\b/i.test(name)) return name;
    }
    return null;
  }

  function parseDate(s) {
    s = s.trim();
    let m = s.match(/^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})/);
    if (m) { let y = +m[3]; if (y < 100) y += 2000; return `${y}-${String(+m[1]).padStart(2, '0')}`; }
    m = s.match(/^([A-Za-z]{3,9})\.?\s*(\d{1,2})?,?\s*(\d{4})/);
    if (m) { const i = MONTHS.indexOf(m[1].slice(0, 3).toLowerCase()); if (i >= 0) return `${m[3]}-${String(i + 1).padStart(2, '0')}`; }
    m = s.match(/^(\d{1,2})[/-](\d{4})/);
    if (m) return `${m[2]}-${String(+m[1]).padStart(2, '0')}`;
    return null;
  }

  function contractEnd(t, sup) {
    const D = '(\\d{1,2}[/-]\\d{1,2}[/-]\\d{2,4}|[A-Za-z]{3,9}\\.?\\s*\\d{0,2},?\\s*\\d{4}|\\d{1,2}[/-]\\d{4})';
    const pats = [
      new RegExp(`(?:contract|agreement|term|fixed[- ]?(?:price|rate)|current\\s*(?:price|rate|plan)|your\\s*(?:price|rate|plan))[^\\n]{0,70}?(?:ends?|expir\\w*|through|thru|until|end\\s*date|expiration\\s*date)\\s*(?:on|date|is|:)?\\s*:?\\s*${D}`, 'i'),
      new RegExp(`(?:expiration|end)\\s*date\\s*(?:of\\s*(?:your\\s*)?(?:contract|agreement))?\\s*:?\\s*${D}`, 'i'),
    ];
    const T = t.replace(/\n/g, ' '), key = sup ? norm(sup).split(' ').find(w => !GENERIC.has(w) && w.length >= 3) : null;
    for (const re of pats) {
      const g = new RegExp(re.source, 'ig');
      let m;
      while ((m = g.exec(T))) {
        if (key && !norm(T.slice(Math.max(0, m.index - 60), m.index + m[0].length)).includes(key)) continue;
        const d = parseDate(m[1]);
        if (d && +d.slice(0, 4) >= 2024 && +d.slice(0, 4) <= 2032) return d;
      }
    }
    return null;
  }

  // On a bill with both electric and gas (Duke), only look at lines near that bill's units for its
  // supplier and contract date, so an electric supplier isn't credited with the gas.
  function catLines(L, cat) {
    const other = cat === 'electric' ? 'gas' : 'electric';
    const u = new RegExp(`\\b(${UNIT_RE[cat]})\\b`, 'i'), o = new RegExp(`\\b(${UNIT_RE[other]})\\b`, 'i');
    return L.filter((x, i) => u.test(x) || (!o.test(x) && [L[i - 1], L[i + 1]].some(y => y && u.test(y) && !o.test(y))));
  }

  function parseCat(t, L, cat, suppliers, both, def) {
    const ptc = priceToCompare(L, cat);
    const CL = both ? catLines(L, cat) : L, ct = both ? CL.join('\n') : t;
    const sup = findSupplier(ct, suppliers);
    const use = usage(L, cat);
    let cands = rateCandidates(L, cat);
    // When a supplier serves you, the supplier's price is the one that matters; never pick the PTC line.
    if (sup) cands = cands.filter(c => !c.ptc && !(ptc && Math.abs(c.v - ptc) < 1e-4 && c.score < 3));
    else cands = cands.filter(c => !c.ptc);
    cands.sort((a, b) => b.score - a.score);
    let rate = cands.length && cands[0].score > 0 ? cands[0].v : null, how = rate ? 'read' : null;
    const avg = avgUsage(L, cat);
    let useN = use, useHow = use ? 'month' : null;
    if (rate && cands[0].usage && (!useN || cands[0].score >= 3)) useN = cands[0].usage;
    if (avg) { useN = avg.v; useHow = avg.how; }
    if (!rate && sup) {
      const d = supplyDollars(L);
      if (d && useN) { const v = d / useN; const [lo, hi] = RANGE[cat]; if (v >= lo && v <= hi) { rate = v; how = 'worked out'; } }
    }
    // Rate equal to the standard price and no supplier named: the visitor pays the standard price.
    const std = ptc || def;
    // Say "standard price" only with evidence: the bill's own standard price was read and no supplier
    // was named, or the rate read matches today's standard price. Otherwise leave it for the visitor.
    const standard = !sup && ((!rate && !!ptc) || (rate && std && Math.abs(rate - std) / std < 0.01));
    if (standard) rate = null;
    return {
      cat, rate: rate == null ? null : +rate.toFixed(cat === 'electric' ? 4 : 4), rateHow: how,
      usage: useN, usageHow: useHow, supplier: sup, ptc, standard, contractEnd: !both ? contractEnd(t) : sup ? contractEnd(t, sup) : null,
    };
  }

  function parseBill(text, suppliers, defs) {
    const t = clean(text), L = lines(t);
    const u = findUtilities(t);
    const cats = ['electric', 'gas'].filter(c => u[c]);
    if (!cats.length) {                          // no utility name read: guess the bill type from units
      if (/\bkwh\b/i.test(t)) cats.push('electric');
      if (/\b(ccf|mcf|therms?)\b/i.test(t)) cats.push('gas');
    }
    const res = {};
    for (const c of cats) res[c] = { utility: u[c], ...parseCat(t, L, c, suppliers && suppliers[c], cats.length > 1, defs && u[c] && defs[u[c]]) };
    return { bills: res, chars: t.length };
  }

  // ------------------------------------------------------------------- UI
  const V = 'vendor/';
  let worker = null, pdfjs = null;

  function loadScript(src) {
    return new Promise((ok, no) => { const s = document.createElement('script'); s.src = src; s.onload = ok; s.onerror = () => no(new Error('load ' + src)); document.head.appendChild(s); });
  }

  async function ocr(file, prog) {
    if (!root.Tesseract) await loadScript(V + 'ocr/tesseract.min.js');
    if (!worker) {
      const base = new URL(V + 'ocr/', location.href).href;
      worker = await root.Tesseract.createWorker('eng', 1, {
        workerPath: base + 'worker.min.js', corePath: base, langPath: base.replace(/\/$/, ''),
        workerBlobURL: false, cacheMethod: 'write',
        logger: m => { if (m.status === 'recognizing text') prog(40 + Math.round(m.progress * 60), 'Reading your bill'); else if (/load|initializ/.test(m.status)) prog(Math.min(38, 5 + Math.round((m.progress || 0) * 33)), 'Getting the reader ready (first time only)'); },
      });
    }
    const img = await prepImage(file);
    const { data } = await worker.recognize(img, { rotateAuto: true });
    root.RBScan.lastConf = data.confidence; root.RBScan.lastText = data.text;
    return data.text || '';
  }

  // Shrink big phone photos and boost contrast: faster and more accurate on a phone.
  async function prepImage(file) {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' }).catch(() => null);
    if (!bmp) return file;
    // Aim for about 2,400 px on the long side: shrink big photos, enlarge small screenshots
    // (Tesseract reads small print much better when it's bigger).
    const long = Math.max(bmp.width, bmp.height), k = Math.min(2.5, 2400 / long);
    const c = document.createElement('canvas');
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    const g = c.getContext('2d', { willReadFrequently: true });
    g.filter = 'grayscale(1) contrast(1.35)';
    g.drawImage(bmp, 0, 0, c.width, c.height);
    return c;
  }

  async function pdfText(file, prog) {
    if (!pdfjs) {
      pdfjs = await import(new URL(V + 'pdfjs/pdf.min.mjs', location.href).href);
      pdfjs.GlobalWorkerOptions.workerSrc = new URL(V + 'pdfjs/pdf.worker.min.mjs', location.href).href;
    }
    const doc = await pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()), isEvalSupported: false }).promise;
    let out = '';
    for (let p = 1; p <= Math.min(doc.numPages, 4); p++) {
      prog(20 + Math.round(70 * p / Math.min(doc.numPages, 4)), 'Reading your bill');
      const tc = await (await doc.getPage(p)).getTextContent();
      let lastY = null;
      for (const it of tc.items) {
        const y = it.transform ? Math.round(it.transform[5]) : null;
        out += (lastY !== null && y !== null && Math.abs(y - lastY) > 2 ? '\n' : ' ') + it.str;
        lastY = y;
      }
      out += '\n';
    }
    return out;
  }

  function esc(s) { return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }

  function suppliersFrom(D) {
    const s = { electric: new Set(), gas: new Set() };
    for (const u of D.utilities) for (const o of u.offers) s[u.cat].add(o.s);
    return { electric: [...s.electric], gas: [...s.gas] };
  }

  function dlg() {
    let d = document.getElementById('scanD');
    if (d) return d;
    d = document.createElement('dialog');
    d.id = 'scanD'; d.className = 'scand'; d.setAttribute('aria-labelledby', 'scanH');
    d.innerHTML = `<form method="dialog" class="scanx"><button aria-label="Close">×</button></form>
<h2 id="scanH" tabindex="-1" autofocus>Read my bill</h2><div id="scanBody"></div>`;
    document.body.appendChild(d);
    d.addEventListener('close', () => { const i = document.getElementById('scanF'); if (i) i.value = ''; });
    return d;
  }

  function progress(p, msg) {
    const b = document.getElementById('scanBody');
    b.innerHTML = `<p>${esc(msg)}… <b>${p}%</b></p><div class="scanbar"><i style="width:${p}%"></i></div>
<p class="small">Your bill is read on this device. It is never uploaded or saved.</p>`;
  }

  function confirmForm(res, env) {
    const b = document.getElementById('scanBody');
    const cats = Object.keys(res.bills);
    if (!cats.length) {
      b.innerHTML = `<p><b>We couldn't read this bill.</b> Try a sharper photo of the first page, flat and in good light, or a PDF from your utility's website. You can also type the rate in yourself (<a href="bill.html">where to find it</a>).</p><p><button type="button" class="btn" id="scanAgain">Try another photo</button></p>`;
      document.getElementById('scanAgain').onclick = () => { env.dialog.close(); env.pick(); };
      return;
    }
    const first = cats.includes(env.cat) ? env.cat : cats[0];
    const opts = c => env.D.utilities.filter(u => u.cat === c).map(u => u.name);
    const unit = c => c === 'electric' ? 'kWh' : 'ccf';
    const sec = c => {
      const r = res.bills[c];
      const miss = '<span class="scanmiss">Not found, please check your bill</span>';
      return `<fieldset class="scanf" data-cat="${c}" ${c === first ? '' : 'hidden'}>
<label>Utility<select name="u">${r.utility ? '' : '<option value="">Pick your utility</option>'}${opts(c).map(n => `<option${n === r.utility ? ' selected' : ''}>${esc(n)}</option>`).join('')}</select></label>
<label>Supplier<input name="s" value="${esc(r.supplier || (r.standard ? 'None, I pay the standard price' : ''))}" placeholder="Supplier name on your bill"></label>
<label>Your rate (per ${unit(c)})<input name="r" inputmode="decimal" value="${r.rate != null ? r.rate : ''}" placeholder="${r.standard ? 'Leave blank: standard price' : 'e.g. 0.0950'}"></label>
${r.rate == null && !r.standard ? miss : ''}${r.rateHow === 'worked out' ? '<span class="small">Worked out from your supply charges and usage.</span>' : ''}
<label>${r.usageHow === 'year' ? 'Monthly usage, from your yearly total' : r.usageHow === 'average' ? 'Monthly usage, your bill\'s average' : 'Usage this bill'} (${unit(c)})<input name="n" inputmode="decimal" value="${r.usage != null ? r.usage : ''}" data-v="${r.usage != null ? r.usage : ''}" data-how="${r.usageHow || ''}"></label>${r.usage == null ? miss : ''}
<label>Contract ends<input name="e" type="month" value="${r.contractEnd || ''}"></label>
${r.ptc ? `<p class="small">Standard price printed on your bill: $${r.ptc.toFixed(4)} per ${unit(c)}.</p>` : ''}
</fieldset>`;
    };
    b.innerHTML = `<p><b>Check these numbers against your bill.</b> Fix anything we got wrong, then tap Use these.</p>
${cats.length > 1 ? `<p class="scant">${cats.map(c => `<button type="button" data-c="${c}" aria-pressed="${c === first}">${c === 'electric' ? 'Electric' : 'Gas'}</button>`).join('')}</p>` : ''}
${cats.map(sec).join('')}
<p class="scana"><button type="button" class="btn" id="scanUse">Use these</button> <button type="button" class="lnk" id="scanRe">Try another photo</button></p>
<p class="small">Read on this device. Your bill is never uploaded or saved.</p>`;
    b.querySelectorAll('.scant button').forEach(x => x.onclick = () => {
      b.querySelectorAll('.scant button').forEach(y => y.setAttribute('aria-pressed', y === x));
      b.querySelectorAll('.scanf').forEach(f => f.hidden = f.dataset.cat !== x.dataset.c);
    });
    document.getElementById('scanRe').onclick = () => { env.dialog.close(); env.pick(); };
    document.getElementById('scanUse').onclick = () => {
      const f = b.querySelector('.scanf:not([hidden])'), c = f.dataset.cat;
      const v = n => f.querySelector(`[name=${n}]`).value.trim();
      const r = v('r').replace(/[^0-9.]/g, ''), n = v('n').replace(/[^0-9.]/g, '');
      const ni = f.querySelector('[name=n]'), how = ni.value.trim() === ni.dataset.v ? ni.dataset.how : '';
      env.apply({ cat: c, utility: v('u'), rate: r, usage: n, usageHow: how, contractEnd: v('e'), supplier: v('s') });
      env.dialog.close();
    };
  }

  // What kind of file this is. Bills saved from a utility's website are usually PDFs; phone
  // photos are JPG, PNG or HEIC (iPhone). Everything is read here on the device: nothing is uploaded.
  async function fileKind(file) {
    const t = (file.type || '').toLowerCase(), n = (file.name || '').toLowerCase();
    if (t === 'application/pdf' || /\.pdf$/.test(n)) return 'pdf';
    if (/hei[cf]/.test(t) || /\.hei[cf]$/.test(n)) return 'heic';
    try {  // a HEIC file with no type or the wrong name
      const b = new TextDecoder().decode(await file.slice(8, 12).arrayBuffer());
      if (/^(heic|heix|hevc|hevx|mif1|msf1)$/.test(b)) return 'heic';
    } catch (_) {}
    if (/^image\/(jpeg|png|webp|gif|bmp)$/.test(t) || /\.(jpe?g|png|webp|gif|bmp)$/.test(n)) return 'image';
    return 'other';
  }

  // Most browsers other than Safari can't open iPhone HEIC photos, so turn them into a JPEG here
  // on the device first (vendor/heic, loaded only when needed). Safari opens them as they are.
  async function heicToJpeg(file) {
    const bmp = await createImageBitmap(file).catch(() => null);
    if (bmp) { bmp.close && bmp.close(); return file; }
    progress(6, 'Opening your iPhone photo');
    if (!root.HeicTo) await loadScript(V + 'heic/heic-to.js');
    return await root.HeicTo({ blob: file, type: 'image/jpeg', quality: 0.92 });
  }

  function cantRead(env, why) {
    document.getElementById('scanBody').innerHTML = `<p><b>${why}</b> We can read a PDF of your bill, or a photo or screenshot saved as JPG, PNG or HEIC.</p>`
      + '<ul><li>Saved your bill from your utility\'s website? Use the PDF they give you.</li><li>Other file types: take a screenshot of the first page and use that.</li></ul>'
      + '<p><button type="button" class="btn" id="scanAgain">Pick another file</button></p>'
      + '<p class="small">You can also type your rate in yourself (<a href="bill.html">where to find it</a>).</p>';
    document.getElementById('scanAgain').onclick = () => { env.dialog.close(); env.pick(); };
    if (root.goatcounter && root.goatcounter.count) root.goatcounter.count({ path: 'bill-read/unreadable', event: true });
  }

  async function run(file, env) {
    const d = env.dialog;
    if (!d.open) d.showModal();
    progress(3, 'Opening your bill');
    try {
      const kind = await fileKind(file);
      if (kind === 'other') { cantRead(env, 'This file type can\'t be read.'); return; }
      const isPdf = kind === 'pdf';
      if (kind === 'heic') file = await heicToJpeg(file);
      const text = isPdf ? await pdfText(file, progress) : await ocr(file, progress);
      if (!isPdf && root.RBScan.lastConf < 50) {
        document.getElementById('scanBody').innerHTML = `<p><b>This photo is hard to read.</b> For the best result:</p><ul><li>Lay the first page flat in good light, no shadows.</li><li>Fill the screen with the page and hold the phone straight above it.</li><li>Or use the PDF of your bill from your utility's website or app.</li></ul><p><button type="button" class="btn" id="scanAgain">Try another photo</button></p><p class="small">You can also type your rate in yourself (<a href="bill.html">where to find it</a>).</p>`;
        document.getElementById('scanAgain').onclick = () => { env.dialog.close(); env.pick(); };
        if (root.goatcounter && root.goatcounter.count) root.goatcounter.count({ path: 'bill-read/photo/unclear', event: true });
        return;
      }
      const res = parseBill(text, suppliersFrom(env.D), Object.fromEntries(env.D.utilities.map(u => [u.name, u.def])));
      if (root.goatcounter && root.goatcounter.count) root.goatcounter.count({ path: 'bill-read/' + (isPdf ? 'pdf' : 'photo') + '/' + (Object.keys(res.bills).length ? 'ok' : 'none'), event: true });
      confirmForm(res, env);
    } catch (e) {
      cantRead(env, 'We couldn\'t read this file.');
      if (root.console) console.error(e);
    }
  }

  root.RBScan = { parseBill, run, dlg };
  if (typeof module !== 'undefined') module.exports = { parseBill };
})(typeof window !== 'undefined' ? window : globalThis);
