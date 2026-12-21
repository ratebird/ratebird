# Moving Ratebird to its own domain

Everything that writes the site's address (pages, canonical tags, sitemap, social cards, alert emails, link checker) reads it from `scripts/site_url.py`, which uses the `CNAME` file when there is one.

## 1. At the domain registrar (DNS)
For `getratebird.com` (the bare domain) add:

| Type | Name | Value |
|---|---|---|
| A | @ | 185.199.108.153 |
| A | @ | 185.199.109.153 |
| A | @ | 185.199.110.153 |
| A | @ | 185.199.111.153 |
| AAAA | @ | 2606:50c0:8000::153 |
| AAAA | @ | 2606:50c0:8001::153 |
| AAAA | @ | 2606:50c0:8002::153 |
| AAAA | @ | 2606:50c0:8003::153 |
| CNAME | www | ratebird.github.io |

Delete any "parking" A records or URL forwarding the registrar added. Leave the MX records alone if email is set up there.

## 2. Verify the domain with GitHub (stops anyone else claiming it)
GitHub org **ratebird** > Settings > Pages > Add a domain > `getratebird.com`. GitHub shows a TXT record to add at the registrar, then click Verify.

## 3. Turn it on
Repo **ratebird/ratebird** > Settings > Pages > Custom domain: `getratebird.com` > Save. GitHub commits a `CNAME` file; that push runs "Rebuild generated pages", which rewrites every address and adds `robots.txt`. (Or run `python scripts/set_domain.py getratebird.com` in a PR.) When the certificate is ready (minutes to an hour), tick **Enforce HTTPS**.

The old address `ratebird.github.io/ratebird/...` redirects to the new domain automatically, so old links keep working.

## 4. After the switch
- Google Search Console: add a **Domain** property for `getratebird.com` (DNS TXT check), submit `https://getratebird.com/sitemap.xml`, and use Change of Address from the old property if offered.
- Bing Webmaster Tools: import from Search Console.
- GoatCounter: Settings > site domain to `getratebird.com` (counting keeps working either way).
- Buttondown: update the newsletter's website link.
- Update links in social bios and post drafts.
