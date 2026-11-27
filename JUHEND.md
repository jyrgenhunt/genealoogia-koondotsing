# Genealoogia koondotsing – avalikuks veebileheks (tasuta)

Sama programm töötab kahel moel:

- **Oma arvutis:** topeltklõps `kaivita.bat` → avaneb http://127.0.0.1:8765 (nagu seni).
- **Internetis:** Renderi tasuta server → aadress kujul `https://genealoogia-koondotsing.onrender.com`.

Midagi pole vaja paigaldada, sest programm kasutab ainult Pythoni standardteeki.

---

## 1. Ko-fi konto (annetuste jaoks, ~5 min)

1. Mine aadressile https://ko-fi.com ja loo tasuta konto.
2. Ühenda **PayPal** või **Stripe** (Settings → Payments). Annetused laekuvad otse sinna.
3. Kopeeri oma lehe aadress, näiteks `https://ko-fi.com/jurgen`.

Ko-fi Free ei võta lihtsatelt annetustelt teenustasu. Maha läheb ainult PayPali või Stripe'i makse tasu.

## 2. GitHubi hoidla (~5 min)

1. Loo tasuta konto aadressil https://github.com.
2. Vajuta **New repository**, anna nimeks `genealoogia-koondotsing` ja vali **Public**.
3. Vajuta **uploading an existing file** ja lohista sinna kõik selle kausta failid:
   `koondotsing.py`, `render.yaml`, `requirements.txt`, `kaivita.bat`, `JUHEND.md`, `.gitignore`.
4. Vajuta **Commit changes**.

## 3. Render (~5 min)

1. Mine aadressile https://render.com ja logi sisse GitHubi kontoga.
2. Vali **New → Blueprint** ja seejärel oma `genealoogia-koondotsing` hoidla.
   Render loeb failist `render.yaml` kõik seaded ise: Python, Frankfurdi server, tasuta pakett.
3. Kui küsitakse **KOFI_URL** väärtust, kleebi sinna oma Ko-fi aadress.
4. Vajuta **Apply**. Mõne minuti pärast on leht üleval aadressil
   `https://genealoogia-koondotsing.onrender.com`.

Kui tahad Ko-fi aadressi hiljem muuta: Render → teenus → **Environment** → `KOFI_URL`.

Koodi uuendamine: lae GitHubis uus `koondotsing.py` üles (vana asemele). Render paneb uue versiooni automaatselt üles.

---

## Mida tasuta pakett tähendab

- **Uinumine:** kui lehel pole 15 minutit ühtegi külastust, jääb server magama. Järgmine külastaja ootab umbes 1 minuti, enne kui leht avaneb. Pärast seda töötab kõik tavalise kiirusega.
- **750 tundi kuus:** sellest jagub ühele serverile terveks kuuks.
- Kui kasutajaid tuleb palju ja ooteaeg hakkab segama, maksab uinumiseta pakett 7 $ kuus. Selle võivad katta annetused.

## Allikate kaitse (juba sisse ehitatud)

- **Vahemälu:** sama otsingu tulemust hoitakse 6 tundi, nii et allikaid ei küsita uuesti. Kui mõni allikas andis vea, tulemust vahemällu ei panda.
- **Piirang:** ühelt IP-aadressilt on lubatud kuni 15 otsingut minutis.
- Seadeid saab Renderis muuta (Environment): `CACHE_TTL` (sekundites) ja `RATE_LIMIT`.

## Enne laiemalt jagamist

- Lehe jalus on kirjas, et andmed pärinevad avalikest registritest, ja iga kirje juures on link allikale.
- Kui kasutajaid tuleb palju, tasub Surmaregistrile ja Rahvusarhiivile teada anda. Neil võib olla ametlik API, mis on kõigile kindlam.
- Kui mõni sait blokeerib serveri päringud, näitab leht selle allika juures punast „viga“ märki ja teised allikad töötavad edasi.
