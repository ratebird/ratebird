# Ratebird

Free Ohio electric and natural gas rate checker. Compares every supplier offer on PUCO's Apples to Apples chart against your current rate.

- `index.html` – the site (static, no build step)
- `data.json` – today's offers, refreshed daily by `.github/workflows/refresh.yml`
- `scripts/refresh.py` – pulls each utility's chart and CSV export; keeps the last good copy of any utility that fails

Offers and default prices come from PUCO's Apples to Apples chart (energychoice.ohio.gov). Ratebird is independent and not affiliated with PUCO, any utility or supplier.
