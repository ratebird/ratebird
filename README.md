# Ratebird

Free Ohio electric and natural gas rate checker. Compares every supplier offer on PUCO's Apples to Apples chart against your current rate.

- `index.html` – the site (static, no build step)
- `data.json` – today's offers, refreshed daily by `.github/workflows/refresh.yml`
- `scripts/refresh.py` – pulls each utility's chart and CSV export; keeps the last good copy of any utility that fails

Offers and default prices come from PUCO's Apples to Apples chart (energychoice.ohio.gov). Ratebird is independent and not affiliated with PUCO, any utility or supplier.

## Analytics and search
- Visit counts: GoatCounter (cookie-free, no personal data) at ratebird.goatcounter.com. Supplier link clicks are counted as `switch-click/<site>` events, alert-form opens as `alerts-open`.
- Search: `sitemap.xml`, canonical tags, Open Graph image (`og-image.png`) and JSON-LD. Google Search Console is verified by the meta tag in `index.html`; keep it. If the site moves to its own domain, update the canonical, og:url and sitemap URLs.

## Bill reader

"Read my bill from a photo or PDF" (rate box on the Electric and Gas pages) loads `billscan.js` on first tap. Photos are read with Tesseract (WebAssembly) and PDFs with pdf.js, both self-hosted in `vendor/` (see `vendor/README.md`), so the bill never leaves the visitor's device. `parseBill()` picks out the utility, supplier, supply rate, usage and contract end date; the visitor confirms them before they fill the form. Photos read with under 50% confidence get retake tips instead of guesses. First use downloads about 7 MB (cached after).
