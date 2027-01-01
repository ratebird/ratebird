"""Recheck the 'Who to call' numbers in scripts/city_detail.json. Report only: never edits a number.
Opens each contact's official page and looks for the phone digits on it.
  OK              the page loads and shows the number
  NUMBER MISSING  the page loads but the number isn't on it: a person checks; a wrong number comes off the same day
  COULDN'T CHECK  the page blocks robots or didn't load: the Search lead checks it by hand in a browser
Use: python scripts/check_contacts.py [City]. Run monthly and on demand."""
import json, re, sys, urllib.request

UA = 'Mozilla/5.0 (compatible; RatebirdLinkCheck/1.0; +https://getratebird.com)'


def digits(s):
    return re.sub(r'\D', '', s)


def page_digits(url):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=25) as r:
        text = r.read().decode('utf-8', 'replace')
    return digits(re.sub(r'<[^>]+>', ' ', text))


def main():
    data = json.load(open('scripts/city_detail.json'))
    want = sys.argv[1:] or list(data)
    cache, bad = {}, 0
    for city in want:
        d = data[city]
        print(f'== {city} (last confirmed {d["checked"]})')
        for x in d['contacts']:
            url = x['url']
            if url not in cache:
                try:
                    cache[url] = page_digits(url)
                except Exception as e:
                    cache[url] = e
            got = cache[url]
            num = digits(x['phone'])[-10:]
            if isinstance(got, Exception):
                res = f"COULDN'T CHECK ({type(got).__name__}: {str(got)[:60]})"
            elif num in got or (len(num) <= 3 and x.get('alt_phone') and digits(x['alt_phone'])[-10:] in got):
                res = 'OK'
            else:
                res = 'NUMBER MISSING'
                bad += 1
            print(f'  {res:16} {x["phone"]:15} {x["who"]}  {url}')
    if bad:
        print(f'\n{bad} number(s) not found on their official page. A person checks each before anything changes.')


if __name__ == '__main__':
    main()
