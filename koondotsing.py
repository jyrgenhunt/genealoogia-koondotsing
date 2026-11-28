#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Genealoogia koondotsing – üks päring korraga mitmesse genealoogilisse registrisse.

  1. Surmaregister                  https://surmaregister.ee
  2. Rahvusarhiivi pereregister AIS https://ais.ra.ee/et/content/family
  3. Kalmistuportaal                https://www.kalmistud.ee
  4. Tartu kalmistud (GIS)          https://gis.tartulv.ee/kalmistud
  5. Saaremaa kalmistud (GIS)       https://gis.saaremaavald.ee

Käivitus:  python koondotsing.py      -> avab brauseris http://127.0.0.1:8765
Ainult Pythoni standardteek (3.8+).
"""
import json, os, re, sys, threading, time, unicodedata, webbrowser
import urllib.request, urllib.parse, http.cookiejar
from html.parser import HTMLParser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

# Serverirežiim: kui keskkonnas on PORT (Render jt), kuulatakse kõiki aadresse ja brauserit ei avata.
SERVER_MODE = bool(os.environ.get("PORT"))
PORT = int(os.environ.get("PORT") or 8765)
HOST = "0.0.0.0" if SERVER_MODE else "127.0.0.1"
KOFI_URL = os.environ.get("KOFI_URL", "")
GOATCOUNTER = os.environ.get("GOATCOUNTER", "")      # nt jyrgenhunt -> https://jyrgenhunt.goatcounter.com          # nt https://ko-fi.com/sinunimi – tühi = nuppu ei näidata
CACHE_TTL = int(os.environ.get("CACHE_TTL", 6 * 3600))   # sama otsingu tulemus hoitakse 6 h
RATE_LIMIT = int(os.environ.get("RATE_LIMIT", 15))        # otsinguid minutis ühelt IP-lt
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Genealoogia-koondotsing/3.0 (isiklik sugupuu-uurimine)"
TIMEOUT = 30
MAX_ROWS = 2000           # ühe allika maksimaalne kirjete arv

SR, AIS, KP, TA, SA = "Surmaregister", "AIS pereregister", "Kalmistuportaal", "Tartu kalmistud", "Saaremaa kalmistud"
EM, OF, IS, NS = "Memoriaal (EMMA)", "Ohvitserid 1918–1940", "ISIK biograafiad", "Natsiohvrid 1941–44"
ALL_SOURCES = [SR, AIS, KP, TA, SA, EM, OF, IS, NS]
NEEDS_LAST = {KP, OF, IS}          # need otsivad perekonnanime järgi

# milliseid tingimusi iga allikas oskab arvestada
SUPPORT = {
    SR:  {"first", "last", "birth", "death"},
    AIS: {"first", "last", "birth", "patronymic", "admin_unit"},
    KP:  {"first", "last", "birth", "death", "burial", "kp_cemetery"},
    TA:  {"first", "last", "birth", "death", "burial", "tartu_cemetery"},
    SA:  {"first", "last", "birth", "death", "saare_cemetery"},
    EM:  {"first", "last", "birth", "death"},
    OF:  {"first", "last", "birth", "death"},
    IS:  {"first", "last", "birth", "death"},
    NS:  {"first", "last", "birth", "death"},
}
FILTER_LABEL = {"birth": "sünniaja", "death": "surmaaja", "burial": "matuseaja", "patronymic": "isanime",
                "admin_unit": "omavalitsuse", "kp_cemetery": "kalmistu", "tartu_cemetery": "kalmistu",
                "saare_cemetery": "kalmistu", "first": "eesnime", "last": "perenime"}


# ======================================================================
# abifunktsioonid
# ======================================================================
def opener(with_cookies=False):
    handlers = [urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())] if with_cookies else []
    op = urllib.request.build_opener(*handlers)
    op.addheaders = [("User-Agent", UA), ("Accept-Language", "et,en;q=0.8")]
    return op


def get(url, op=None, data=None):
    op = op or opener()
    if data is not None:
        data = urllib.parse.urlencode(data, doseq=True).encode()
    with op.open(url, data=data, timeout=TIMEOUT) as r:
        return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")


def iso_from_any(s):
    """'12.03.1966', '1966-03-12', '1890', epoch-ms -> '1966-03-12' / '1890'."""
    if s is None or s == "":
        return ""
    if isinstance(s, (int, float)):
        d = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=s) + timedelta(hours=3)
        return d.strftime("%Y-%m-%d")
    s = str(s).strip()
    m = re.match(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return m.group(0)
    m = re.match(r"^(\d{4})$", s)
    return m.group(1) if m else s


def parse_user_date(s, end=False):
    """Kasutaja sisestus: '1905', '03.1905', '17.03.1905', '1905-03-17' -> date või None."""
    s = (s or "").strip()
    if not s:
        return None
    try:
        m = re.fullmatch(r"(\d{4})", s)
        if m:
            y = int(m.group(1)); return datetime(y, 12, 31) if end else datetime(y, 1, 1)
        m = re.fullmatch(r"(\d{1,2})[./](\d{4})", s)
        if m:
            y, mo = int(m.group(2)), int(m.group(1))
            if end:
                nxt = datetime(y + (mo == 12), mo % 12 + 1, 1); return nxt - timedelta(days=1)
            return datetime(y, mo, 1)
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
        if m:
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
        if m:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        pass
    raise ValueError(f"Kuupäev '{s}' – kasuta kuju 1905, 03.1905 või 17.03.1905")


def norm(s):
    s = unicodedata.normalize("NFC", (s or "")).strip().lower()
    return re.sub(r"[\s\-]+", " ", s)


def strip_accents(s):
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", strip_accents(s)).strip("-")


def esc_sql(s):
    return (s or "").replace("'", "''").upper()


def first_token(s):
    return re.split(r"[ \-]", (s or "").strip())[0]


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables, self.row, self.cell, self.in_cell, self.link = [], None, "", False, None

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.row, self.link = [], None
        elif tag in ("td", "th") and self.row is not None:
            self.in_cell, self.cell = True, ""
        elif tag == "a" and self.row is not None and self.link is None and a.get("href"):
            self.link = a["href"]

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.in_cell:
            self.row.append(re.sub(r"\s+", " ", self.cell).strip()); self.in_cell = False
        elif tag == "tr" and self.row is not None and self.tables:
            self.tables[-1].append((self.row, self.link)); self.row = None

    def handle_data(self, d):
        if self.in_cell:
            self.cell += d


class FormParser(HTMLParser):
    """Vormi väljade vaikeväärtused + iga selecti valikud."""
    def __init__(self, form_action_part):
        super().__init__()
        self.want, self.inside, self.fields, self.options = form_action_part, False, [], {}
        self.sel, self.sel_val, self.sel_first, self.opt_val, self.opt_txt = None, None, None, None, None

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "form" and self.want in (a.get("action") or ""):
            self.inside = True
        if not self.inside:
            return
        if tag == "input" and a.get("name"):
            t = (a.get("type") or "text").lower()
            if (t in ("checkbox", "radio") and "checked" not in a) or t in ("submit", "button"):
                return
            self.fields.append((a["name"], a.get("value", "")))
        elif tag == "select" and a.get("name"):
            self.sel, self.sel_val, self.sel_first = a["name"], None, None
            self.options[self.sel] = []
        elif tag == "option" and self.sel:
            v = a.get("value", "")
            if self.sel_first is None: self.sel_first = v
            if "selected" in a: self.sel_val = v
            self.opt_val, self.opt_txt = v, ""

    def handle_data(self, d):
        if self.opt_val is not None:
            self.opt_txt += d

    def handle_endtag(self, tag):
        if tag == "option" and self.sel and self.opt_val is not None:
            self.options[self.sel].append((self.opt_val, self.opt_txt.strip())); self.opt_val = None
        elif tag == "select" and self.sel:
            self.fields.append((self.sel, self.sel_val if self.sel_val is not None else (self.sel_first or "")))
            self.sel = None
        elif tag == "form" and self.inside:
            self.inside = False


def rec(source, first, last, birth="", death="", burial="", place="", extra="", url="", photo=""):
    return {"source": source, "first": (first or "").strip(), "last": (last or "").strip(),
            "birth": iso_from_any(birth), "death": iso_from_any(death), "burial": iso_from_any(burial),
            "place": (place or "").strip(), "extra": (extra or "").strip(), "url": url, "photo": photo}


# ======================================================================
# Päringud. F = filtrite sõnastik:
#   first, last, patronymic, admin_unit, kp_cemetery, kp_mode, tartu_cemetery, saare_cemetery
#   birth_from/birth_to/death_from/death_to/burial_from/burial_to -> datetime või None
# ======================================================================
def d_ym(d): return d.strftime("%Y-%m")
def d_et(d): return d.strftime("%d.%m.%Y")
def d_sql(d): return d.strftime("%Y-%m-%d")


# ---------- 1. Surmaregister ----------
def q_surmaregister(F):
    p = {}
    if F.get("first"): p["eesnimi"] = F["first"]
    if F.get("last"): p["perenimi"] = F["last"]
    for key, a, b in (("birth", "synd_alates", "synd_kuni"), ("death", "alates", "kuni")):
        if F.get(key + "_from"): p[a] = d_ym(F[key + "_from"])
        if F.get(key + "_to"): p[b] = d_ym(F[key + "_to"])
    if not p:
        return []
    out, page = [], 1
    while len(out) < MAX_ROWS:
        p["lk"] = page
        d = json.loads(get("https://surmaregister.ee/api/otsi?" + urllib.parse.urlencode(p)))
        if d.get("error"):
            raise RuntimeError(d.get("statusMessage") or d.get("message"))
        for r in d.get("results", []):
            fn, ln = (r.get("first_name") or "").title(), (r.get("last_name") or "").title()
            out.append(rec(SR, fn, ln, r.get("birth_date"), r.get("death_date"),
                           url=f"https://surmaregister.ee/isik/{r['id']}/{slug(fn + ' ' + ln)}"))
        if page >= (d.get("totalPages") or 1):
            break
        page += 1
    # Surmaregister filtreerib kuu täpsusega – lõikame päeva täpsusega üle
    return [r for r in out if date_in(r["birth"], F.get("birth_from"), F.get("birth_to"))
            and date_in(r["death"], F.get("death_from"), F.get("death_to"))]


def date_in(iso, a, b):
    if not (a or b):
        return True
    if not iso:
        return False
    if len(iso) == 4:   # ainult aasta
        y = int(iso)
        return (not a or y >= a.year) and (not b or y <= b.year)
    try:
        d = datetime.strptime(iso[:10], "%Y-%m-%d")
    except ValueError:
        return True
    return (not a or d >= a) and (not b or d <= b)


# ---------- 2. Rahvusarhiivi pereregister ----------
def q_ais(F):
    p = {"per-page": 100}
    for k, n in (("first", "first_name"), ("last", "last_name"), ("patronymic", "patronymic"), ("admin_unit", "admin_unit")):
        if F.get(k): p[n] = F[k]
    if F.get("birth_from"): p["from"] = d_et(F["birth_from"])
    if F.get("birth_to"): p["until"] = d_et(F["birth_to"])
    if F.get("birth_exact"): p["birth_date"] = F["birth_exact"]
    if len(p) == 1:
        return []
    out, page = [], 1
    while len(out) < MAX_ROWS:
        p["page"] = page
        url = "https://ais.ra.ee/et/content/family/search?" + urllib.parse.urlencode(p)
        h = get(url)
        tp = TableParser(); tp.feed(h)
        got = 0
        for t in tp.tables:
            if not t or "Eesnimi" not in " ".join(t[0][0]):
                continue
            head = t[0][0]; ix = {x: i for i, x in enumerate(head)}
            for cells, link in t[1:]:
                if len(cells) < len(head):
                    continue
                g = lambda k: cells[ix[k]] if k in ix else ""
                extra = " · ".join(x for x in [("isanimi " + g("Isanimi")) if g("Isanimi") else "",
                                                g("Säiliku pealkiri"), g("Leidandmed"),
                                                ("kaader " + g("Kaadrid")) if g("Kaadrid") else ""] if x)
                out.append(rec(AIS, g("Eesnimi"), g("Perekonnanimi"), g("Sünniaeg"), place=g("Omavalitsus"),
                               extra=extra, url=urllib.parse.urljoin(url, link) if link else url))
                out[-1]["patronymic"] = g("Isanimi")
                ref, fr = g("Leidandmed"), (g("Kaadrid").split() or [""])[0]
                if ref:
                    out[-1]["links"] = [("originaal Saagas", "https://www.ra.ee/dgs/_purl.php?shc=" +
                                         urllib.parse.quote(ref + (":" + fr if fr else ""), safe=".:"))]
                got += 1
        m = re.search(r"Näitan\s+\d+-(\d+)\s+tulemust\s+(\d+)", h)
        if not got or not m or int(m.group(1)) >= int(m.group(2)):
            break
        page += 1
    return out


# ---------- 3. Kalmistuportaal ----------
KP_BASE = "https://www.kalmistud.ee/search/deceased"


def q_kalmistud(F):
    if not F.get("last"):
        return []
    op = opener(with_cookies=True)        # iga otsing eraldi seansiga (sait mäletab eelmist otsingut)
    fp = FormParser("/search/deceased"); fp.feed(get(KP_BASE, op))
    over = {"deceased_filter[firstName]": F.get("first", ""), "deceased_filter[lastName]": F["last"],
            "deceased_filter[searchType]": F.get("kp_mode") or "tapne",
            "deceased_filter[cemetery]": F.get("kp_cemetery", "")}
    for key, n in (("birth", "birthDate"), ("death", "deathDate"), ("burial", "burialDate")):
        if F.get(key + "_from"): over[f"deceased_filter[{n}][from]"] = d_et(F[key + "_from"])
        if F.get(key + "_to"): over[f"deceased_filter[{n}][to]"] = d_et(F[key + "_to"])
    data, have_mode = [], False
    for k, v in fp.fields:
        if k in over: v = over[k]
        if k == "deceased_filter[searchMode][]": have_mode, v = True, "deceased"
        data.append((k, v))
    if not have_mode: data.append(("deceased_filter[searchMode][]", "deceased"))
    data.append(("search-deceased", "Otsin maetut"))
    tp = TableParser(); tp.feed(get(KP_BASE, op, data=data))
    out = []
    for t in tp.tables:
        if not t or "Maetu" not in " ".join(t[0][0]):
            continue
        for cells, link in t[1:]:
            if len(cells) < 6:
                continue
            name = cells[0].split()
            out.append(rec(KP, " ".join(name[:-1]), name[-1] if name else "", cells[1], cells[2], cells[3],
                           place=cells[5], extra=cells[4],
                           url=urllib.parse.urljoin(KP_BASE, link) if link else "https://www.kalmistud.ee/"))
    return out


# ---------- 4./5. ArcGIS (Tartu, Saaremaa) ----------
def arcgis_query(url, where):
    out, offset = [], 0
    while len(out) < MAX_ROWS:
        p = {"f": "json", "where": where, "outFields": "*", "returnGeometry": "false",
             "resultOffset": offset, "resultRecordCount": 1000}
        d = json.loads(get(url + "?" + urllib.parse.urlencode(p)))
        if d.get("error"):
            raise RuntimeError(d["error"].get("message"))
        feats = [f["attributes"] for f in d.get("features", [])]
        out += feats
        if not d.get("exceededTransferLimit") or not feats:
            break
        offset += len(feats)
    return out


def q_tartu(F):
    w = []
    if F.get("first"): w.append(f"UPPER(E_nimi) LIKE '%{esc_sql(F['first'])}%'")
    if F.get("last"): w.append(f"UPPER(P_nimi) LIKE '%{esc_sql(F['last'])}%'")
    if F.get("tartu_cemetery"): w.append(f"Nimi = '{F['tartu_cemetery'].replace(chr(39), chr(39)*2)}'")
    for key, fld in (("birth", "Sy_aeg"), ("death", "Su_aeg"), ("burial", "Ma_aeg")):
        if F.get(key + "_from"): w.append(f"{fld} >= DATE '{d_sql(F[key + '_from'])}'")
        if F.get(key + "_to"): w.append(f"{fld} < DATE '{d_sql(F[key + '_to'] + timedelta(days=1))}'")
    if not w:
        return []
    rows = arcgis_query("https://gis.tartulv.ee/arcgis/rest/services/Kalmistu/KA_avalik_maetu/FeatureServer/0/query",
                        " AND ".join(w))
    return [rec(TA, a.get("E_nimi"), a.get("P_nimi"), a.get("Sy_aeg"), a.get("Su_aeg"), a.get("Ma_aeg"),
                place=a.get("Nimi"), extra="plats " + (a.get("P_kood") or ""),
                url="https://gis.tartulv.ee/kalmistud/?page=Otsingud") for a in rows]


def q_saaremaa(F):
    w = []
    if F.get("first"): w.append(f"UPPER(e_nimi) LIKE '%{esc_sql(F['first'])}%'")
    if F.get("last"): w.append(f"UPPER(p_nimi) LIKE '%{esc_sql(F['last'])}%'")
    if F.get("saare_cemetery"): w.append(f"nimi = '{F['saare_cemetery'].replace(chr(39), chr(39)*2)}'")
    for key, fld in (("birth", "sy_aasta"), ("death", "su_aasta")):
        if F.get(key + "_from"): w.append(f"{fld} >= {F[key + '_from'].year}")
        if F.get(key + "_to"): w.append(f"{fld} <= {F[key + '_to'].year}")
    if not w:
        return []
    rows = arcgis_query("https://gis.saaremaavald.ee/arcgis/rest/services/Kalmistud/Maetu_v_a/MapServer/0/query",
                        " AND ".join(w))
    out = [rec(SA, a.get("e_nimi"), a.get("p_nimi"), a.get("sy_aeg"), a.get("su_aeg"), a.get("ma_aeg"),
               place=(a.get("nimi") or "") + " kalmistu", extra="plats " + (a.get("p_kood") or ""),
               url="https://gis.saaremaavald.ee/portal/apps/webappviewer/index.html?id=35a4d7e6174948358174e5db574b7440",
               photo=a.get("photo_url") or "") for a in rows]
    # aasta täpsusega server-filter -> lõikame kuupäeva täpsusega üle
    return [r for r in out if date_in(r["birth"], F.get("birth_from"), F.get("birth_to"))
            and date_in(r["death"], F.get("death_from"), F.get("death_to"))]


def local_filter(rows, F):
    """Nime ja kuupäevade järelfilter allikatele, mis serveris neid ei filtreeri."""
    fn, ln = norm(F.get("first", "")), norm(F.get("last", ""))
    out = []
    for r in rows:
        if ln and not (strip_accents(norm(r["last"])) == strip_accents(ln) or
                       strip_accents(ln) in strip_accents(norm(r["last"])).split(" ")):
            continue
        if fn and not any(strip_accents(t).startswith(strip_accents(first_token(fn)))
                          for t in re.split(r"[ \-()]+", norm(r["first"])) if t):
            continue
        if date_in(r["birth"], F.get("birth_from"), F.get("birth_to")) and \
           date_in(r["death"], F.get("death_from"), F.get("death_to")):
            out.append(r)
    return out


# ---------- 6. Memoriaal / EMMA (Eesti Mälu Instituut) ----------
def q_emma(F):
    words = " ".join(x for x in (F.get("first"), F.get("last")) if x)
    if not words:
        return []
    q = {"query": {"bool": {"must": {"multi_match": {"query": words, "fields": ["perenimi", "eesnimi", "perenimed", "eesnimed"],
                                                       "operator": "and", "type": "cross_fields"}},
                            "must_not": {"term": {"redirect": ""}}}},
         "size": 500, "sort": {"perenimi.raw": "asc"},
         "_source": ["redirect", "perenimi", "eesnimi", "isanimi", "emanimi", "sünd", "surm", "id", "emem", "wwii", "evo",
                     "kirjed.kirje", "kirjed.allika_nimetus"]}
    req = urllib.request.Request("https://www.memoriaal.ee/.netlify/functions/search", data=json.dumps(q).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        d = json.loads(r.read().decode())
    out = []
    for h in d.get("hits", {}).get("hits", []):
        a = h.get("_source", {})
        if a.get("redirect"):
            continue
        kinds = [k for k, on in (("kommunismiohver", a.get("emem")), ("sõjapõgenik", a.get("wwii")),
                                 ("ohvitser", a.get("evo"))) if on]
        kir = [k.get("kirje", "") for k in (a.get("kirjed") or [])]
        extra = " · ".join(x for x in [", ".join(kinds),
                                       ("isa " + a["isanimi"].title()) if a.get("isanimi") else "",
                                       ("ema " + a["emanimi"].title()) if a.get("emanimi") else ""] if x)
        if kir:
            extra += (" · " if extra else "") + " | ".join(kir[:3])[:600]
        url = f"https://www.memoriaal.ee/baas/?q={a.get('id')}"   # EMMA leht – töötab iga kirje jaoks
        rr = rec(EM, (a.get("eesnimi") or "").title(), (a.get("perenimi") or "").title(), a.get("sünd"), a.get("surm"),
                 extra=extra, url=url)
        rr["patronymic"] = (a.get("isanimi") or "").title()
        out.append(rr)
    return local_filter(out, {k: v for k, v in F.items() if k not in ("first", "last")})


# ---------- 7. Eesti ohvitserid 1918–1940 (Sõjamuuseum) ----------
def q_officers(F):
    if not F.get("last"):
        return []
    op = opener(with_cookies=True)
    u = "http://prosopos.esm.ee/index.aspx?type=1"
    h = get(u, op)
    data = []
    for m in re.finditer(r"<input[^>]*>", h):
        tag = m.group(0)
        if 'type="hidden"' not in tag:
            continue
        n = re.search(r'name="([^"]+)"', tag); v = re.search(r'value="([^"]*)"', tag)
        if n:
            data.append((n.group(1), html_unescape(v.group(1) if v else "")))
    data += [("ctl00$ContentPlaceHolder3$ctl00$tbSearch", F["last"]),
             ("ctl00$ContentPlaceHolder3$ctl00$rblPersonTypeSrch", "-1")]
    tp = TableParser(); tp.feed(get(u, op, data=data))
    out = []
    for t in tp.tables:
        for cells, _ in t:
            if len(cells) == 9 and re.fullmatch(r"\d+", cells[0] or ""):
                links = parse_link_cell(cells[2])
                extra = cells[8]
                url = "http://prosopos.esm.ee/index.aspx?type=1"
                rr = rec(OF, cells[5], cells[4], cells[6], cells[7], extra=extra, url=url)
                rr["links"] = links
                out.append(rr)
    return local_filter(out, F)


def parse_link_cell(c):
    """'Nimi - http://...Nimi2 - http://...' -> [(nimi, url), ...]"""
    parts = re.split(r" - (https?://)", c or "")
    out, name = [], parts[0]
    for i in range(1, len(parts), 2):
        rest = parts[i + 1]
        m = re.match(r"(.*?\.(?:jpg|png|pdf)|.*?shc=[A-Z]+\.[\w.]+:\d+|.*?id=\d+)(.*)$", rest) if i + 2 < len(parts) else None
        url, nxt = (m.group(1), m.group(2)) if m else (rest, "")
        out.append((name.strip(), parts[i] + url)); name = nxt
    return out


def html_unescape(s):
    import html as _h
    return _h.unescape(s)


# ---------- 8. ISIK – Eesti biograafiline andmebaas ----------
def q_isik(F):
    if not F.get("last"):
        return []
    base = "https://galerii.kirmus.ee/biblioserver/isik/index.php"
    h = get(base, data={"from": "data.normform", "q": F["last"], "m": "browse"})
    out = []
    for m in re.finditer(r"<tr[^>]*>\s*<td[^>]*><p><a id=underline href=index\.php\?id=(\d+)>([^<]*)</a></td>\s*"
                         r"<td[^>]*><p><a[^>]*>([^<]*)</a></td>\s*<td[^>]*><p><a[^>]*>([^<]*)</a>", h):
        pid, name, b, d = m.groups()
        name = html_unescape(name)
        last, _, first = name.partition(",")
        out.append(rec(IS, first.strip(), last.strip(), b.strip(), d.strip(), extra="biograafia",
                       url=f"{base}?id={pid}"))
    return local_filter(out, F)


# ---------- 9. Natsiohvrid 1941–1944 (Eesti Mälu Instituut, avalikud CSV-d) ----------
_NS_CACHE = {}


def _ns_rows():
    if "rows" in _NS_CACHE:
        return _NS_CACHE["rows"]
    import csv, io
    rows = []
    for key, label in (("all", "hukatud / vanglas hukkunud 1941–44"), ("jews", "mõrvatud Eesti juut 1941–44")):
        txt = get(f"https://eesti-malu-instituut.github.io/dtable/data/echo_{key}.csv")
        lines = txt.splitlines()
        start = next(i for i, l in enumerate(lines) if l.startswith("Kirjekood,"))
        for r in csv.DictReader(io.StringIO("\n".join(lines[start:]))):
            info = " · ".join(x for x in [label, r.get("Isanimi") and "isa " + r["Isanimi"].title(),
                                          r.get("Elukoht"), r.get("i_Amet"), r.get("i_Asjaolud"), r.get("i_Süüdistus")] if x)
            rr = rec(NS, (r.get("Eesnimi") or "").title(), (r.get("Perekonnanimi") or "").title(), r.get("Sünd"),
                     r.get("Surm"), place=r.get("Elukoht") or "", extra=info,
                     url=f"https://eesti-malu-instituut.github.io/dtable/?lang=et&data={key}")
            rr["patronymic"] = (r.get("Isanimi") or "").title()
            rr["_alt"] = norm((r.get("Perekonnanime variandid") or "") + " " + (r.get("Eesnime variandid") or ""))
            rows.append(rr)
    _NS_CACHE["rows"] = rows
    return rows


def q_ns(F):
    if not (F.get("first") or F.get("last")):
        return []
    return [dict(r) for r in local_filter(_ns_rows(), F)]


# ---------- Sõjahauad (Sõjamuuseum) – ainult nimi, kuupäevi pole ----------
def q_wargraves(last, first=""):
    h = get("https://esm.ee/hauad/?" + urllib.parse.urlencode({"filter_name": last}))
    out = []
    for m in re.finditer(r'lwgList__col--name">\s*<a href="([^"]+)">([^<]+)</a>.*?lwgList__col--address">\s*([^<]*?)\s*</div>', h, re.S):
        url, name, addr = m.group(1), html_unescape(m.group(2)).strip(), html_unescape(m.group(3)).strip()
        parts = name.split()
        if not parts or not similar_last(parts[-1], last):
            continue
        if first and not similar_first(" ".join(parts[:-1]), first):
            continue
        out.append({"source": "Sõjahauad", "name": name, "place": addr, "url": url})
    return out


QUERY = {SR: q_surmaregister, AIS: q_ais, KP: q_kalmistud, TA: q_tartu, SA: q_saaremaa,
         EM: q_emma, OF: q_officers, IS: q_isik, NS: q_ns}


# ======================================================================
# valikute nimekirjad (omavalitsused, kalmistud) – laetakse taustal
# ======================================================================
OPTIONS = {"admin_unit": [], "kp_cemetery": [], "tartu_cemetery": [], "saare_cemetery": [], "errors": {}}


def load_options():
    def ais():
        fp = FormParser("family"); fp.feed(get("https://ais.ra.ee/et/content/family"))
        opts = fp.options.get("admin_unit") or []
        if not opts:   # vormi action võib puududa – võta kogu lehelt
            h = get("https://ais.ra.ee/et/content/family")
            m = re.search(r'<select[^>]*name="admin_unit"[^>]*>(.*?)</select>', h, re.S)
            opts = re.findall(r'value="(\d+)"[^>]*>([^<]+)', m.group(1)) if m else []
        OPTIONS["admin_unit"] = [(v, t) for v, t in opts if v]

    def kp():
        fp = FormParser("/search/deceased"); fp.feed(get(KP_BASE, opener(True)))
        OPTIONS["kp_cemetery"] = [(v, t) for v, t in fp.options.get("deceased_filter[cemetery]", []) if v]

    def distinct(url, field):
        p = {"f": "json", "where": "1=1", "outFields": field, "returnDistinctValues": "true",
             "returnGeometry": "false", "orderByFields": field}
        d = json.loads(get(url + "?" + urllib.parse.urlencode(p)))
        return [(f["attributes"][field], f["attributes"][field]) for f in d.get("features", []) if f["attributes"].get(field)]

    jobs = {"admin_unit": ais, "kp_cemetery": kp,
            "tartu_cemetery": lambda: OPTIONS.__setitem__("tartu_cemetery", distinct(
                "https://gis.tartulv.ee/arcgis/rest/services/Kalmistu/KA_avalik_maetu/FeatureServer/0/query", "Nimi")),
            "saare_cemetery": lambda: OPTIONS.__setitem__("saare_cemetery", distinct(
                "https://gis.saaremaavald.ee/arcgis/rest/services/Kalmistud/Maetu_v_a/MapServer/0/query", "nimi"))}
    for k, fn in jobs.items():
        try:
            fn()
        except Exception as e:
            OPTIONS["errors"][k] = str(e)


# ======================================================================
# kes otsingus osaleb
# ======================================================================
def active_filters(F):
    act = set()
    for k in ("first", "last", "patronymic", "admin_unit", "kp_cemetery", "tartu_cemetery", "saare_cemetery"):
        if F.get(k): act.add(k)
    for k in ("birth", "death", "burial"):
        if F.get(k + "_from") or F.get(k + "_to"): act.add(k)
    return act


def plan(F, enabled):
    """-> {allikas: None (osaleb) | põhjus (jääb välja)}"""
    act = active_filters(F)
    cem = {k for k in act if k.endswith("_cemetery")}
    res = {}
    for s in ALL_SOURCES:
        if s not in enabled:
            res[s] = "välja lülitatud"; continue
        if s in NEEDS_LAST and not F.get("last"):
            res[s] = "vajab perekonnanime"; continue
        if cem and not (cem & SUPPORT[s]):
            res[s] = "valitud on teise registri kalmistu"; continue
        miss = [k for k in act - cem if k not in SUPPORT[s]]
        if miss:
            res[s] = "ei toeta " + ", ".join(sorted({FILTER_LABEL[k] for k in miss})) + " tingimust"; continue
        if not (act & SUPPORT[s]):
            res[s] = "pole ühtki sobivat tingimust"; continue
        res[s] = None
    return res


def run_sources(srcs, F_by_source):
    results, status = [], {}
    with ThreadPoolExecutor(max_workers=9) as ex:
        futs = {s: ex.submit(QUERY[s], F_by_source[s]) for s in srcs}
        for s, f in futs.items():
            try:
                try:
                    rs = f.result(timeout=TIMEOUT * 4)
                except Exception:
                    rs = QUERY[s](F_by_source[s])          # üks kordusproov
                results += rs
                status[s] = {"ok": True, "count": len(rs)}
            except Exception as e:
                status[s] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return results, status


# ======================================================================
# sama isiku tuvastamine
# ======================================================================
def similar_first(a, b):
    a, b = norm(a), norm(b)
    ta, tb = first_token(a), first_token(b)
    if not ta or not tb:
        return False
    if ta == tb or a.startswith(b) or b.startswith(a):
        return True
    return SequenceMatcher(None, strip_accents(ta), strip_accents(tb)).ratio() >= 0.8


def similar_last(a, b):
    a, b = strip_accents(norm(a)), strip_accents(norm(b))
    return a == b or (min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.88)


def same_dates(p, r):
    pb, rb = p.get("birth") or "", r.get("birth") or ""
    if pb and rb:
        if len(pb) >= 10 and len(rb) >= 10:
            return pb[:10] == rb[:10]
        return pb[:4] == rb[:4] and (bool(p.get("death") and r.get("death") and p["death"] == r["death"])
                                     or not (p.get("death") and r.get("death")))
    pd, rd = p.get("death") or "", r.get("death") or ""
    return bool(pd and rd and pd[:10] == rd[:10])


def is_same(p, r):
    return similar_last(p["last"], r["last"]) and similar_first(p["first"], r["first"]) and same_dates(p, r)


def summarize(recs, fuzzy=False):
    best = lambda f: max((x.get(f) or "" for x in recs), key=len, default="")
    pat = next((x.get("patronymic") for x in recs if x.get("patronymic")), "")
    return {"first": best("first"), "last": best("last"), "birth": best("birth"), "death": best("death"),
            "burial": best("burial"), "patronymic": pat,
            "sources": sorted({x["source"] for x in recs}, key=ALL_SOURCES.index), "records": recs,
            "fuzzy": fuzzy or len({norm(x["first"] + " " + x["last"]) for x in recs}) > 1,
            "names": sorted({(x["first"] + " " + x["last"]).strip() for x in recs})}


def group_people(records):
    groups, buckets = [], {}         # ämbrid perenime algustähtede järgi (kiirus)
    for r in sorted(records, key=lambda x: -len(x.get("birth") or "")):   # täpsed kuupäevad ees
        bk = strip_accents(norm(r["last"]))[:3] + "|" + strip_accents(norm(first_token(r["first"])))[:1]
        bucket = buckets.setdefault(bk, [])
        for g in bucket:
            if any(is_same(x, r) for x in g):
                g.append(r); break
        else:
            g = [r]; groups.append(g); bucket.append(g)
    people = [summarize(g) for g in groups]
    people.sort(key=lambda p: (-len(p["sources"]), p["last"].lower(), p["birth"] or "9999", p["first"].lower()))
    return people


# ======================================================================
# otsing ja täpsustus
# ======================================================================
def search(F, enabled):
    pl = plan(F, enabled)
    srcs = [s for s, why in pl.items() if why is None]
    results, status = run_sources(srcs, {s: F for s in srcs})
    for s, why in pl.items():
        if why: status[s] = {"skipped": why}
    return {"status": status, "people": group_people(results), "ran": srcs}


def refine(person, have):
    """Valitud isikule otsib teistest registritest: perenimi + sünniaeg (või eesnimi)."""
    first, last = person.get("first", ""), person.get("last", "")
    birth, death = person.get("birth", ""), person.get("death", "")
    ft = first_token(first)
    bd = datetime.strptime(birth[:10], "%Y-%m-%d") if len(birth) >= 10 else None
    by = int(birth[:4]) if birth[:4].isdigit() else None
    dd = datetime.strptime(death[:10], "%Y-%m-%d") if len(death) >= 10 else None
    F = {}
    for s in ALL_SOURCES:
        if s in have:
            continue
        f = {"last": last}
        if s == SR:
            # Surmaregister otsib täpse eesnimega -> otsime perenime + sünnikuu järgi (leiab ka teised nimekujud)
            if bd: f.update(birth_from=bd.replace(day=1), birth_to=bd)
            elif dd: f.update(death_from=dd.replace(day=1), death_to=dd)
            elif by: f.update(first=first, birth_from=datetime(by, 1, 1), birth_to=datetime(by, 12, 31))
            else: f["first"] = first
        elif s == AIS:
            if bd: f["birth_exact"] = bd.strftime("%d.%m.%Y")
            elif by: f.update(first=ft, birth_from=datetime(by, 1, 1), birth_to=datetime(by, 12, 31))
            else: f["first"] = ft
        elif s == KP:
            f.update(first=ft, kp_mode="osa")
        else:   # Tartu, Saaremaa – sünniaeg puudub sageli, otsime nimeosa järgi
            f["first"] = ft
        F[s] = f
    with ThreadPoolExecutor(max_workers=1) as ex:
        wg_f = ex.submit(q_wargraves, last, ft)
        results, status = run_sources(list(F), F)
        try:
            wargraves = wg_f.result(timeout=TIMEOUT * 2)
        except Exception as e:
            wargraves = []; status["Sõjahauad"] = {"ok": False, "error": str(e)}
    matched = [r for r in results if is_same(person, r)]
    for s in status:
        if status[s].get("ok"):
            status[s]["matched"] = sum(1 for r in matched if r["source"] == s)
    return {"status": status, "records": matched, "wargraves": wargraves}


def filters_from_query(q):
    g = lambda k: (q.get(k, [""])[0] or "").strip()
    F = {k: g(k) for k in ("first", "last", "patronymic", "admin_unit", "kp_cemetery", "kp_mode",
                           "tartu_cemetery", "saare_cemetery")}
    for k in ("birth", "death", "burial"):
        F[k + "_from"] = parse_user_date(g(k + "_from"))
        F[k + "_to"] = parse_user_date(g(k + "_to"), end=True)
    enabled = set(g("sources").split(",")) & set(ALL_SOURCES) if g("sources") else set(ALL_SOURCES)
    return F, enabled


# ======================================================================
# veebiliides
# ======================================================================
PAGE = r"""<!DOCTYPE html><html lang="et"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Genealoogia koondotsing</title>
<style>
:root{--bg:#f5f3ef;--card:#fff;--ink:#22262b;--mut:#6c737a;--line:#e3dfd8;--acc:#7a4b2a}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--ink)}
header{background:#2f3a33;color:#fff;padding:14px 20px}header h1{margin:0;font-size:19px}header p{margin:2px 0 0;color:#c9d3cc;font-size:13px}
#f{background:var(--card);border-bottom:1px solid var(--line);padding:14px 20px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:8px}
input,select{padding:8px 10px;border:1px solid #cfc9bf;border-radius:7px;font-size:14.5px;background:#fff}
input.n{width:170px}input.d{width:112px}select{max-width:260px}
button{padding:9px 18px;border:0;border-radius:7px;background:var(--acc);color:#fff;font-size:15px;cursor:pointer}
button.sm{padding:5px 11px;font-size:13px;background:#2f3a33}
.lbl{font-size:12.5px;color:var(--mut);min-width:78px}
details{margin-top:4px}summary{cursor:pointer;color:var(--acc);font-size:14px;margin-bottom:6px}
fieldset{border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin:6px 0}legend{font-size:12.5px;font-weight:600;padding:0 4px}
.srcs label{font-size:13.5px;margin-right:12px;white-space:nowrap}
#st{padding:10px 20px 0;display:flex;gap:7px;flex-wrap:wrap}.chip{font-size:12.5px;padding:3px 10px;border-radius:99px;background:#e9e5de}
.chip.err{background:#f6d6d2;color:#8a2016}.chip.ok b{color:#2c6b3f}.chip.skip{background:#eee;color:#888}
#hint{margin:8px 20px 0;padding:8px 12px;background:#fff6dc;border:1px solid #ecd9a0;border-radius:8px;font-size:13.5px;display:none}
main{padding:0 20px 40px;max-width:1200px}.p{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:10px 0;padding:12px 14px}
.p.multi{border-left:4px solid #2c6b3f}.nm{font-weight:650;font-size:16.5px}.dt{color:var(--mut);margin-left:8px}
.tags{display:inline-flex;gap:4px;margin-left:8px;vertical-align:2px;flex-wrap:wrap}.t{font-size:11px;padding:1px 7px;border-radius:4px;color:#fff;white-space:nowrap}
.s6{background:#6b2d2d}.s7{background:#4a5a2a}.s8{background:#2a4a6b}.s9{background:#555}.s1{background:#5b3e8f}.s2{background:#1f6f8b}.s3{background:#8a5a1f}.s4{background:#2c6b3f}.s5{background:#9b2f4c}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:13.5px}td{padding:5px 6px;border-top:1px solid var(--line);vertical-align:top}
td.src{white-space:nowrap}a{color:var(--acc)}img.ph{max-height:70px;border-radius:4px}
.ref{font-size:12.5px;color:var(--mut);margin-top:6px}.new td{background:#eef7ef}
.empty{color:var(--mut);padding:30px 0}.manual{font-size:13px;color:var(--mut);padding:8px 20px 0}.manual a{margin-right:10px}
.warn{font-size:12.5px;color:#8a5a1f}
</style></head><body>
<header><h1>Genealoogia koondotsing</h1><p>Üks päring korraga mitmesse Eesti ja välismaa genealoogilisse registrisse – tulemused koondatakse isikute kaupa.
 Andmed pärinevad avalikest registritest, iga kirje juures on link allikale.</p></header>
<form id="f" autocomplete="off">
 <div class="row">
  <input class="n" name="first" placeholder="Eesnimi">
  <input class="n" name="last" placeholder="Perekonnanimi">
  <input class="n" name="patronymic" placeholder="Isanimi (AIS)">
  <button>Otsi</button>
 </div>
 <div class="row"><span class="lbl">Sündinud</span><input class="d" name="birth_from" placeholder="alates"> – <input class="d" name="birth_to" placeholder="kuni">
  <span class="lbl" style="margin-left:10px">Surnud (kui teada)</span><input class="d" name="death_from" placeholder="alates"> – <input class="d" name="death_to" placeholder="kuni">
  <span style="font-size:12px;color:#6c737a">kuupäev: 1905 · 03.1905 · 17.03.1905</span></div>
 <details id="adv"><summary>Lisatingimused registrite kaupa</summary>
  <fieldset><legend><span class="t s2">AIS pereregister</span></legend>
   <span class="lbl">Omavalitsus</span> <select name="admin_unit"><option value="">– kõik –</option></select></fieldset>
  <fieldset><legend><span class="t s3">Kalmistuportaal</span></legend>
   <span class="lbl">Kalmistu</span> <select name="kp_cemetery"><option value="">– kõik –</option></select>
   <select name="kp_mode"><option value="tapne">täpne nimi</option><option value="osa">nimeosa</option></select>
   <span class="lbl" style="margin-left:8px">Maetud</span><input class="d" name="burial_from" placeholder="alates"> – <input class="d" name="burial_to" placeholder="kuni"></fieldset>
  <fieldset><legend><span class="t s4">Tartu kalmistud</span></legend>
   <span class="lbl">Kalmistu</span> <select name="tartu_cemetery"><option value="">– kõik –</option></select></fieldset>
  <fieldset><legend><span class="t s5">Saaremaa kalmistud</span></legend>
   <span class="lbl">Kalmistu</span> <select name="saare_cemetery"><option value="">– kõik –</option></select></fieldset>
  <div class="srcs" style="margin-top:6px"><span class="lbl">Registrid:</span></div>
 </details>
 <div class="row" style="margin:6px 0 0"><label style="font-size:13px"><input type="checkbox" id="only"> näita ainult mitmes registris leitud isikuid</label></div>
</form>
<div class="manual" id="man"></div><div id="st"></div><div id="hint"></div>
<main id="out"><div class="empty">Otsing leiab nii elavaid kui ka surnud inimesi: sünniandmed tulevad pereregistrist ja biograafilistest andmebaasidest, surma- ja matmisandmed surmaregistrist ja kalmistutelt.<br>Sisesta vähemalt üks tingimus (eesnimi, perenimi, isanimi, omavalitsus, kalmistu või ajavahemik) ja vajuta „Otsi“.<br>
Isanimi ja omavalitsus töötavad ainult AIS-is. Kalmistuportaal, ohvitseride andmebaas ja ISIK vajavad perekonnanime. Kui mõni register otsingust välja jääb, vajuta isiku juures „Otsi teistest registritest“.</div></main>
<footer style="padding:10px 20px 40px;max-width:1200px;font-size:13px;color:#555;border-top:1px solid #e3dfd8">
<p><b>Andmed pärinevad avalikest registritest, iga kirje juures on link allikale.</b> Programm ei salvesta otsinguid ega andmeid – iga otsing küsib info otse allikast.</p>
<details open><summary style="cursor:pointer;color:#7a4b2a">Allikad</summary>
<p style="margin:6px 0 2px"><b>Otse otsingus</b></p><ul style="margin:0;padding-left:20px;line-height:1.7">
<li><a target=_blank href="https://surmaregister.ee/">Surmaregister</a> – surmakanded, sünni- ja surmakuupäevad</li>
<li><a target=_blank href="https://ais.ra.ee/et/content/family">Rahvusarhiivi AIS – pereregister</a> – sünniandmed, isanimi, omavalitsus, viide originaalile Saagas</li>
<li><a target=_blank href="https://www.kalmistud.ee/">Kalmistuportaal (Haudi)</a> – maetud, hauaplatsid üle Eesti</li>
<li><a target=_blank href="https://gis.tartulv.ee/kalmistud/">Tartu kalmistud</a> ja <a target=_blank href="https://gis.saaremaavald.ee/portal/apps/webappviewer/index.html?id=35a4d7e6174948358174e5db574b7440">Saaremaa kalmistud</a> – kalmistute GIS-registrid (Saaremaal ka hauakivi fotod)</li>
<li><a target=_blank href="https://www.memoriaal.ee/baas/">EMMA – Eesti Mälu ja Migratsiooni Andmestu</a> (Eesti Mälu Instituut) – represseeritud, sõjapõgenikud, sõjas langenud jt</li>
<li><a target=_blank href="http://prosopos.esm.ee/index.aspx?type=1">Eesti ohvitserid 1918–1940</a> (Eesti Sõjamuuseum)</li>
<li><a target=_blank href="https://galerii.kirmus.ee/biblioserver/isik/">ISIK – Eesti biograafiline andmebaas</a> (Kirjandusmuuseum)</li>
<li><a target=_blank href="https://eesti-malu-instituut.github.io/dtable/?lang=et&data=all">Natsionaalsotsialismi ohvrid Eestis 1941–1944</a> (Eesti Mälu Instituut)</li>
<li><a target=_blank href="https://esm.ee/hauad/">Sõjahaudade register</a> (Eesti Sõjamuuseum) – täpsustamisel</li></ul>
<p style="margin:8px 0 2px"><b>Lingina (avaneb brauseris)</b></p><ul style="margin:0;padding-left:20px;line-height:1.7">
<li><a target=_blank href="https://dea.digar.ee/">DIGAR Eesti artiklid</a> (Rahvusraamatukogu) – ajaleheartiklid isiku eluajal</li>
<li><a target=_blank href="https://www.findagrave.com/">Find a Grave</a>, <a target=_blank href="https://billiongraves.com/">BillionGraves</a> – hauad üle maailma</li>
<li><a target=_blank href="https://obd-memorial.ru/">OBD Memorial</a>, <a target=_blank href="https://pamyat-naroda.ru/">Pamjat naroda</a> – Nõukogude armees hukkunud ja teeninud</li>
<li><a target=_blank href="https://collections.arolsen-archives.org/">Arolsen Archives</a> – natsismi ohvrite ja küüditatute dokumendid</li>
<li><a target=_blank href="https://www.myheritage.com/research/collection-10758/estonia-gravestones-1812-2019">MyHeritage: Estonia, Gravestones</a> (tasuline), <a target=_blank href="https://www.ra.ee/dgs/explorer.php">Saaga</a> (Rahvusarhiiv)</li></ul>
<p style="margin:8px 0 2px"><b>Kasulikud kohad (otsi käsitsi)</b></p><ul style="margin:0;padding-left:20px;line-height:1.7">
<li><a target=_blank href="https://www.volksbund.de/erinnern-gedenken/graebersuche-online">Volksbund Gräbersuche</a> – Saksa sõjaväes hukkunud ja kadunud (ka eestlased), üle 5,4 miljoni kirje; nimi ja kuupäev tuleb seal ise sisestada (PP.KK.AAAA)</li></ul>
</details></footer>
<script>
const SRC=["Surmaregister","AIS pereregister","Kalmistuportaal","Tartu kalmistud","Saaremaa kalmistud","Memoriaal (EMMA)","Ohvitserid 1918–1940","ISIK biograafiad","Natsiohvrid 1941–44"];
const SC={"Surmaregister":"s1","AIS pereregister":"s2","Kalmistuportaal":"s3","Tartu kalmistud":"s4","Saaremaa kalmistud":"s5","Memoriaal (EMMA)":"s6","Ohvitserid 1918–1940":"s7","ISIK biograafiad":"s8","Natsiohvrid 1941–44":"s9","Sõjahauad":"s7"};
const fd=d=>!d?"":d.length===4?d:d.split("-").reverse().join(".");
const e=s=>(s??"").toString().replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const F=document.getElementById('f'); let DATA=null;
document.querySelector('.srcs').insertAdjacentHTML('beforeend',SRC.map(s=>`<label><input type="checkbox" class="src" value="${s}" checked> ${s}</label>`).join(''));
async function loadOpts(n=0){const o=await (await fetch('/api/options')).json(); let missing=false;
 for(const k of ['admin_unit','kp_cemetery','tartu_cemetery','saare_cemetery']){const sel=F.elements[k]; if(sel.options.length>1)continue;
  if(!o[k].length){missing=true;continue} sel.insertAdjacentHTML('beforeend',o[k].map(([v,t])=>`<option value="${e(v)}">${e(t)}</option>`).join(''));}
 if(missing&&n<15)setTimeout(()=>loadOpts(n+1),2000);}
loadOpts();
function recRow(r,cls=''){return `<tr class="${cls}"><td class="src"><span class="t ${SC[r.source]}">${e(r.source)}</span></td>
 <td>${r.birth?'s. '+fd(r.birth):''}${r.death?'<br>† '+fd(r.death):''}${r.burial?'<br>maetud '+fd(r.burial):''}</td>
 <td><b>${e(r.first)} ${e(r.last)}</b><br>${e(r.place)}${r.extra?'<br><span style="color:#6c737a">'+e(r.extra)+'</span>':''}</td>
 <td>${r.photo?`<a href="${e(r.photo)}" target="_blank"><img class="ph" src="${e(r.photo)}" loading="lazy"></a>`:''}</td>
 <td>${r.url?`<a href="${e(r.url)}" target="_blank">ava allikas ↗</a>`:''}${(r.links||[]).map(([n,u])=>`<br><a href="${e(u)}" target="_blank">${e(n)} ↗</a>`).join('')}</td></tr>`}
function ymd(iso,end){if(!iso)return null; const [y,m,d]=iso.split('-'); return m?[y,m,d]:(end?[y,'12','31']:[y,'01','01'])}
function digarUrl(name,p){
 let a=ymd(p.birth,false), b=ymd(p.death,true); const now=new Date().getFullYear();
 if(a&&!b) b=[String(Math.min(+a[0]+100,now)),'12','31'];       // surmaaeg teadmata: kuni 100 aastat pärast sündi
 if(!a&&b) a=[String(Math.max(+b[0]-100,1811)),'01','01'];        // sünniaeg teadmata: 100 aastat enne surma
 const q=new URLSearchParams({a:'q',hs:'1',r:'1',results:'1',txq:'"'+name+'"',txf:'txIN|txTI|txAU|txTA',
  dafdq:a?a[2]:'',dafmq:a?a[1]:'',dafyq:a?a[0]:'',datdq:b?b[2]:'',datmq:b?b[1]:'',datyq:b?b[0]:'',
  e:'-------et-25--1--txt-txIN|txTI|txAU|txTA-------------'});
 return 'https://dea.digar.ee/?'+q.toString()}
function digarLinks(p){const names=new Set(); (p.names||[p.first+' '+p.last]).forEach(n=>{n=n.trim(); if(!n)return; names.add(n);
  const parts=n.split(' '); const ln=parts.pop(); const ft=parts.join(' ').split(/[ -]/)[0]; if(ft&&ft+' '+ln!==n)names.add(ft+' '+ln)});
 const per=(p.birth||p.death)?` (${p.birth?fd(p.birth):'…'} – ${p.death?fd(p.death):'…'})`:'';
 return `<div class="ref">📰 DIGAR ajaleheartiklid${per}: ${[...names].map(n=>`<a target="_blank" href="${e(digarUrl(n,p))}">„${e(n)}“</a>`).join(' · ')}</div>`}
function first_token(s){return (s||'').trim().split(/[ -]/)[0]}
function translit(w){ // eesti -> vene (ligikaudne, OBD ja Pamjat naroda jaoks)
 w=(w||'').toLowerCase(); const V='aeiouõäöüy';
 const multi=[['shtsh','щ'],['tš','ч'],['ts','ц'],['ja','я'],['ju','ю'],['jo','ё'],['je','е'],['ch','х'],['sch','ш']];
 const one={a:'а',b:'б',c:'ц',d:'д',e:'е',f:'ф',g:'г',h:'х',i:'и',j:'й',k:'к',l:'л',m:'м',n:'н',o:'о',p:'п',q:'к',r:'р',s:'с',š:'ш',z:'з',ž:'ж',t:'т',u:'у',v:'в',w:'в',x:'кс',y:'ы',õ:'ы',ä:'я',ö:'ё',ü:'ю'};
 let out='';for(let k=0;k<w.length;){const m=multi.find(([a])=>w.startsWith(a,k)); if(m&&!(m[0][0]==='j'&&k>0&&V.includes(w[k-1])&&false)){out+=m[1];k+=m[0].length;continue}
  const c=w[k]; if(c==='i'&&k>0&&V.includes(w[k-1])&&!(k+1<w.length&&V.includes(w[k+1]))){out+='й';k++;continue}
  if(c==='e'&&k===0){out+='э';k++;continue} out+=one[c]??c;k++}
 return out.charAt(0).toUpperCase()+out.slice(1)}
function extLinks(p){const f=first_token(p.first), l=p.last, by=(p.birth||'').slice(0,4), dy=(p.death||'').slice(0,4), u=encodeURIComponent;
 const fr=translit(f), lr=translit(l);
 const L=[
  ['Find a Grave',`https://www.findagrave.com/memorial/search?firstname=${u(f)}&lastname=${u(l)}${by?`&birthyear=${by}&birthyearfilter=1`:''}${dy?`&deathyear=${dy}&deathyearfilter=1`:''}`],
  ['BillionGraves',`https://billiongraves.com/search/results?given_names=${u(f)}&family_names=${u(l)}${by?`&birth_year=${by}`:''}${dy?`&death_year=${dy}`:''}&year_range=1`],
  ['OBD Memorial',`https://obd-memorial.ru/html/search.htm?f=${u(lr)}&n=${u(fr)}&s=&y=${by}&r=`],
  ['Pamjat naroda',`https://pamyat-naroda.ru/heroes/?last_name=${u(lr)}&first_name=${u(fr)}${by?`&date_birth=${by}`:''}&group=all`],
  ['Arolsen',`https://collections.arolsen-archives.org/en/search?s=${u(f+' '+l)}`],
  ['MyHeritage hauakivid',`https://www.myheritage.com/research?s=1&formId=collection_10758:searchFormDef&formMode=1&useTranslation=1&exactSearch=&colId=10758&p=1&action=query&view_mode=card&qname=Name+fn.${u(f)}+ln.${u(l)}`],
  ['MyHeritage kõik',`https://www.myheritage.com/research?formId=master&formMode=1&action=query&catId=1&qname=Name+fn.${u(f)}+ln.${u(l)}&qevents=List&qrelatives=List`],
  ['Saaga',`https://www.ra.ee/dgs/explorer.php`]];
 return `<div class="ref">🔎 Otsi ka: ${L.map(([n,h])=>`<a target="_blank" href="${e(h)}">${n}</a>`).join(' · ')} <span style="color:#999">(vene kirjas: ${e(fr)} ${e(lr)})</span></div>`}
function card(p,i){const missing=SRC.filter(s=>!p.sources.includes(s));
 return `<div class="p ${p.sources.length>1?'multi':''}" id="p${i}"><span class="nm">${e(p.first)} ${e(p.last)}</span>
 <span class="dt">${p.patronymic?'(isa '+e(p.patronymic)+') ':''}${p.birth?'* '+fd(p.birth):''} ${p.death?' † '+fd(p.death):'<span style="font-size:12px;color:#999">(surmaandmeid leitud allikates pole)</span>'}</span>
 <span class="tags">${p.sources.map(s=>`<span class="t ${SC[s]}">${e(s)}</span>`).join('')}</span>
 ${p.fuzzy?`<div class="warn">⚠ tõenäoliselt sama isik – nimekujud: ${p.names.map(e).join(' / ')}</div>`:''}
 <table>${p.records.map(r=>recRow(r,r._new?'new':'')).join('')}</table>
 ${digarLinks(p)}${extLinks(p)}${p.wargraves?p.wargraves:''}
 <div class="ref" id="ref${i}">${p.refined?p.refined:(missing.length&&(p.birth||p.death)?`<button class="sm" onclick="refine(${i})">Otsi teistest registritest</button> <span>(${missing.join(', ')})</span>`:'')}</div></div>`}
function render(){ if(!DATA)return; const only=document.getElementById('only').checked; const out=document.getElementById('out');
 const ps=DATA.people.map((p,i)=>[p,i]).filter(([p])=>!only||p.sources.length>1);
 if(!ps.length){out.innerHTML='<div class="empty">Tulemusi pole.</div>';return}
 out.innerHTML=`<p style="color:#6c737a;font-size:13px">${ps.length} isikut. Rohelise äärega = leitud mitmest registrist (sama nimi + sünni- või surmaaeg).</p>`+ps.map(([p,i])=>card(p,i)).join('');}
async function refine(i){const p=DATA.people[i]; const box=document.getElementById('ref'+i); box.innerHTML='Otsin teistest registritest…';
 const q=new URLSearchParams({first:p.first,last:p.last,birth:p.birth||'',death:p.death||'',have:p.sources.join(',')});
 try{const d=await (await fetch('/api/refine?'+q)).json(); if(d.error)throw d.error;
  d.records.forEach(r=>{r._new=1;p.records.push(r)}); p.sources=SRC.filter(s=>p.sources.includes(s)||d.records.some(r=>r.source===s));
  const names=new Set(p.records.map(r=>(r.first+' '+r.last).trim())); p.names=[...names]; p.fuzzy=names.size>1;
  for(const f of ['birth','death','burial']){for(const r of p.records){if((r[f]||'').length>(p[f]||'').length)p[f]=r[f]}}
  p.wargraves=(d.wargraves&&d.wargraves.length)?`<div class="ref">🪖 Sõjahaudade registris sama nimega (kuupäevad puuduvad, kontrolli): ${d.wargraves.map(w=>`<a target="_blank" href="${e(w.url)}">${e(w.name)}</a> – ${e(w.place)}`).join('; ')}</div>`:'';
  p.refined='Kontrollitud: '+Object.entries(d.status).map(([s,v])=>v.ok?`${s} – ${v.matched?'<b style="color:#2c6b3f">leitud '+v.matched+'</b>':'ei leitud'}`:`${s} – viga`).join(' · ');
  document.getElementById('p'+i).outerHTML=card(p,i);
 }catch(x){box.innerHTML='<span style="color:#8a2016">Viga: '+e(x)+'</span>'}}
F.onsubmit=async ev=>{ev.preventDefault();
 const fd_=new FormData(F); const q=new URLSearchParams(); for(const [k,v] of fd_) if(v.trim()&&k!=='kp_mode')q.set(k,v.trim());
 if(![...q.keys()].length){alert('Sisesta vähemalt üks tingimus.');return}
 q.set('kp_mode',fd_.get('kp_mode')); q.set('sources',[...document.querySelectorAll('.src:checked')].map(c=>c.value).join(','));
 const fn=encodeURIComponent(fd_.get('first')||''), ln=encodeURIComponent(fd_.get('last')||'');
 document.getElementById('man').innerHTML='Ava käsitsi: '+
  `<a target=_blank href="https://surmaregister.ee/otsi?eesnimi=${fn}&perenimi=${ln}">Surmaregister</a>`+
  `<a target=_blank href="https://ais.ra.ee/et/content/family/search?first_name=${fn}&last_name=${ln}&patronymic=${encodeURIComponent(fd_.get('patronymic')||'')}&admin_unit=${encodeURIComponent(fd_.get('admin_unit')||'')}">AIS</a>`+
  `<a target=_blank href="https://www.kalmistud.ee/">Kalmistuportaal</a><a target=_blank href="https://gis.tartulv.ee/kalmistud/?page=Otsingud">Tartu</a>`+
  `<a target=_blank href="https://gis.saaremaavald.ee/portal/apps/webappviewer/index.html?id=35a4d7e6174948358174e5db574b7440">Saaremaa</a>`;
 const st=document.getElementById('st'), hint=document.getElementById('hint'); st.innerHTML='<span class="chip">Otsin…</span>'; hint.style.display='none'; document.getElementById('out').innerHTML='';
 let d; try{d=await (await fetch('/api/search?'+q)).json(); if(d.error)throw d.error}catch(x){st.innerHTML='<span class="chip err">Viga: '+e(x)+'</span>';return}
 DATA=d;
 st.innerHTML=SRC.map(s=>{const v=d.status[s]||{}; return v.skipped?`<span class="chip skip" title="${e(v.skipped)}">${s}: välja jäetud – ${e(v.skipped)}</span>`:v.ok?`<span class="chip ok">${s}: <b>${v.count}</b></span>`:`<span class="chip err" title="${e(v.error)}">${s}: viga</span>`}).join('');
 const skipped=SRC.filter(s=>d.status[s]&&d.status[s].skipped&&d.status[s].skipped!=='välja lülitatud');
 if(skipped.length){hint.style.display='block'; hint.innerHTML=`Need tingimused sobivad ainult osale registritest, nii et otsingust jäid välja: <b>${skipped.join(', ')}</b>. Kui leiad õige inimese, vajuta tema juures <b>„Otsi teistest registritest“</b>. Siis otsitakse teda neist registritest nime ja sünniaja järgi.`}
 render();};
document.getElementById('only').addEventListener('input',render);
</script></body></html>"""


# ======================================================================
# vahemälu ja päringute piiramine (kaitseb allikaid liigse koormuse eest)
# ======================================================================
_CACHE, _CACHE_LOCK = {}, threading.Lock()
_HITS, _HITS_LOCK = {}, threading.Lock()


def cached(key, fn):
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
    val = fn()
    if any(v.get("ok") is False for v in (val.get("status") or {}).values()):
        return val          # mõni allikas andis vea – ei jäta vahemällu
    with _CACHE_LOCK:
        if len(_CACHE) > 3000:   # vanimad välja
            for k in sorted(_CACHE, key=lambda k: _CACHE[k][0])[:1000]:
                _CACHE.pop(k, None)
        _CACHE[key] = (now, val)
    return val


def rate_ok(ip):
    now = time.time()
    with _HITS_LOCK:
        hits = [t for t in _HITS.get(ip, []) if now - t < 60]
        if len(hits) >= RATE_LIMIT:
            _HITS[ip] = hits
            return False
        hits.append(now); _HITS[ip] = hits
        if len(_HITS) > 5000:
            _HITS.clear()
        return True


def page_html():
    html = PAGE
    if GOATCOUNTER:
        gc = re.sub(r"[^a-z0-9-]", "", GOATCOUNTER.lower())
        html = html.replace("</body></html>", '<script data-goatcounter="https://%s.goatcounter.com/count" '
                            'async src="//gc.zgo.at/count.js"></script></body></html>' % gc)
    if not KOFI_URL:
        return html
    btn = ('<a id="kofi" href="%s" target="_blank" rel="noopener" style="position:fixed;right:16px;bottom:16px;'
           'background:#7a4b2a;color:#fff;padding:10px 16px;border-radius:99px;text-decoration:none;font-size:14px;'
           'box-shadow:0 3px 10px rgba(0,0,0,.2);z-index:9">☕ Toeta koondotsingut</a>') % KOFI_URL.replace('"', "")
    note = ('<p>Koondotsing on tasuta. Kui see on sind aidanud, võid serveri ülalpidamist toetada: '
            '<a target=_blank href="%s">Ko-fi</a>.</p>') % KOFI_URL.replace('"', "")
    return html.replace("</body></html>", btn + "</body></html>").replace(
        "<details open><summary", note + "<details open><summary", 1)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def client_ip(self):
        fwd = self.headers.get("X-Forwarded-For", "")
        return fwd.split(",")[0].strip() if fwd else self.client_address[0]

    def send(self, code, body, ctype="application/json"):
        b = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/":
                return self.send(200, page_html(), "text/html")
            if u.path == "/healthz":
                return self.send(200, "ok", "text/plain")
            if u.path == "/robots.txt":
                return self.send(200, "User-agent: *\nDisallow: /api/\n", "text/plain")
            if u.path == "/api/options":
                return self.send(200, OPTIONS)
            if u.path in ("/api/search", "/api/refine") and not rate_ok(self.client_ip()):
                return self.send(429, {"error": "Liiga palju otsinguid järjest – oota minut ja proovi uuesti."})
            key = u.path + "?" + "&".join(sorted(f"{k}={v[0].strip().lower()}" for k, v in q.items()))
            if u.path == "/api/search":
                F, enabled = filters_from_query(q)
                if not active_filters(F):
                    return self.send(400, {"error": "Sisesta vähemalt üks tingimus."})
                return self.send(200, cached(key, lambda: search(F, enabled)))
            if u.path == "/api/refine":
                g = lambda k: q.get(k, [""])[0]
                person = {"first": g("first"), "last": g("last"), "birth": g("birth"), "death": g("death")}
                if not person["last"]:
                    return self.send(400, {"error": "perenimi puudub"})
                have = set(g("have").split(",")) if g("have") else set()
                return self.send(200, cached(key, lambda: refine(person, have)))
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:
            return self.send(500, {"error": f"{type(e).__name__}: {e}"})
        self.send(404, "not found", "text/plain")


def main():
    threading.Thread(target=load_options, daemon=True).start()
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":      # python koondotsing.py --cli last=Tenn first=Aino patronymic=Jaan
        q = {k: [v] for k, v in (a.split("=", 1) for a in sys.argv[2:])}
        F, enabled = filters_from_query(q)
        res = search(F, enabled)
        print(json.dumps(res["status"], ensure_ascii=False))
        for p in res["people"][:30]:
            print(f'{p["first"]} {p["last"]} isa={p["patronymic"]} *{p["birth"]} †{p["death"]} [{", ".join(p["sources"])}]')
        return
    srv = ThreadingHTTPServer((HOST, PORT), H)
    url = f"http://127.0.0.1:{PORT}/"
    if SERVER_MODE:
        print(f"Genealoogia koondotsing serverirežiimis, port {PORT}", flush=True)
    else:
        print(f"Genealoogia koondotsing töötab: {url}   (sulgemiseks sulge see aken või Ctrl+C)")
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
