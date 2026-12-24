#!/usr/bin/env python3
# ACB Tahta - tahta servisi (root olarak çalışır; sırları tutar, ağı dinler, kilide karar verir)
import os, sys, json, time, hmac, hashlib, secrets, socket, selectors, threading, queue, base64, re
import subprocess, shlex, shutil, stat, struct, pwd, urllib.request, urllib.parse, urllib.error, http.client
from datetime import datetime, date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SURUM = "0.12.0"
AYAR = os.environ.get("ACB_AYAR", "/etc/acb-tahta/ayar.json")
VERI = os.environ.get("ACB_VERI", "/var/lib/acb-tahta")
SOKET = os.environ.get("ACB_SOKET", "/run/acb-tahta/soket")
PORT = int(os.environ.get("ACB_PORT", "47800"))   # okul ağından büyük dosya alma kapısı
TEST = os.environ.get("ACB_TEST") == "1"
QR_SURE = 120          # karekod yenilenme süresi (sn)
YANLIS_SINIR = 5       # bu kadar yanlış koddan sonra bekletir
BEKLEME = 60
DB_DOSYA_SINIR = 16 * 1024 * 1024
MERKEZ_DOSYA_SINIR = 100 * 1024 * 1024
DINLE_SURE = 25        # merkezi sunucuda uzun bekleme (sn)
LISANS_N = 28798159565353262150222235002377816259264742656427277776765654137584945336252952377006825642954475114574739061062347649602702108754566001617805151703462974099036738241210370483996927187343171626859378666424276467790263868492366398515502924254979977600499104768478778507851041693755754340923069808937910347194539885829192565790194129057954813558378294507850288949511153919305752758383082648142993211998581291203807149253125711018446436650787645436850512927761170825603709421238313063091612687165108238498744263779941367622365766277225960574763685388975339351865633303581904978949998869814051240646407771484104898253589
LISANS_E = 65537
LISANS_EK_SURE = 7     # bitişten sonra tanınan gün
YONETICI_KOMUTLARI = ("kilitle", "ac", "kapat", "yeniden", "dosya", "video", "durdur", "yenile", "guncelle", "sayac", "sayac-dur", "duyuru", "duyuru-kapat",
                      "sistem-denetle", "sistem-guncelle", "klasorler", "dagit-sun", "dagit-al", "dagit-iptal")
AKTARIM_KAYIT = VERI + "/aktarim.json"    # süren klasör aktarımı: program yeniden başlarsa kaldığı yerden sürsün
DAGIT_SURE = 12 * 3600                    # bir paylaşım en çok bu kadar açık kalır
DAGIT_SABIR = 20 if TEST else 900         # kaynak tahtaya bu kadar süre ulaşılamazsa aktarım hata ile biter
PARCA_EKI = ".acb-parca"
APT_SECENEK = ["-o", "DPkg::Lock::Timeout=900", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"]
SISTEM_GUNLUK = VERI + "/sistem-guncelleme.log"
ACIK_KAL = VERI + "/acik-kal.json"        # güncelleme sırasında açık olan tahta, yeniden başlayınca açık kalsın diye


def gunluk(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def imza(anahtar, mesaj):
    return hmac.new(anahtar.encode(), mesaj.encode(), hashlib.sha256).hexdigest()


def kod_uret(anahtar, tid, nonce):
    return "%06d" % (int(imza(anahtar, f"kod|{tid}|{nonce}")[:8], 16) % 1000000)


def esit(a, b):
    return hmac.compare_digest(str(a), str(b))


def _b64coz(m):
    return base64.urlsafe_b64decode(m + "=" * (-len(m) % 4))


def imza_dogrula(metin, imza_b64):
    """ACB yayıncı anahtarıyla atılmış RSA-2048/SHA-256 imzasını doğrular."""
    try:
        m = pow(int.from_bytes(_b64coz(imza_b64), "big"), LISANS_E, LISANS_N).to_bytes(256, "big")
        beklenen = (b"\x00\x01" + b"\xff" * 202 + b"\x00"
                    + bytes.fromhex("3031300d060960864801650304020105000420")
                    + hashlib.sha256(metin.encode("utf-8")).digest())
        return hmac.compare_digest(m, beklenen)
    except Exception:
        return False


def surum_sayi(s):
    try:
        return tuple(int(x) for x in str(s).split("."))
    except Exception:
        return (0,)


def surum_listesi_coz(liste, simdiki):
    """Sitedeki sürüm listesini doğrular. Dönüş: (içerik, None) ya da (None, neden)."""
    if not isinstance(liste, dict) or not imza_dogrula(str(liste.get("v", "")), str(liste.get("i", ""))):
        return None, "imza geçersiz"
    try:
        v = json.loads(liste["v"])
        dosyalar = v["dosyalar"]
        for f in dosyalar:
            if f["ad"] != guvenli_ad(f["ad"]) or not re.fullmatch(r"[0-9a-f]{64}", f["sha"]):
                return None, "liste bozuk"
    except Exception:
        return None, "liste bozuk"
    if surum_sayi(v.get("surum")) <= surum_sayi(simdiki):
        return None, "zaten güncel"          # eski sürüme düşürme de böylece engellenir
    if not {"kur.py", "guncelle.py", "acb_tahta_servis.py", "acb_tahta_ekran.py"} <= {f["ad"] for f in dosyalar}:
        return None, "liste eksik"
    return v, None


def lisans_dogrula(metin, u):
    """ACB imzalı lisansı doğrular (RSA-2048, SHA-256). Geçerliyse içeriğini, değilse None döndürür.
    Lisans bir veritabanı adresine (okula) bağlıdır; başka okulda geçmez."""
    try:
        p, s = str(metin).strip().split(".")
        m = pow(int.from_bytes(_b64coz(s), "big"), LISANS_E, LISANS_N).to_bytes(256, "big")
        beklenen = (b"\x00\x01" + b"\xff" * 202 + b"\x00"
                    + bytes.fromhex("3031300d060960864801650304020105000420")
                    + hashlib.sha256(p.encode()).digest())
        if not hmac.compare_digest(m, beklenen):
            return None
        v = json.loads(_b64coz(p).decode("utf-8"))
        if str(v.get("u", "")).rstrip("/") != str(u).rstrip("/"):
            return None
        date.fromisoformat(v["b"])
        return v
    except Exception:
        return None


def lisans_gecerli(v, bugun=None):
    if not v:
        return False
    try:
        return (bugun or date.today()) <= date.fromisoformat(v["b"]) + timedelta(days=LISANS_EK_SURE)
    except Exception:
        return False


def paket_isi_var():
    """Sistem o an paket kuruyor/güncelliyor mu? (Kapatmak açılışı bozabilir.)"""
    try:
        import fcntl
        with open("/var/lib/dpkg/lock-frontend", "w") as f:
            try:
                fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.lockf(f, fcntl.LOCK_UN)
                return False
            except OSError:
                return True
    except Exception:
        return False


def guvenli_ad(ad):
    ad = os.path.basename(str(ad).replace("\\", "/"))
    ad = re.sub(r"[^\w .()\-]", "_", ad).strip().lstrip(".")
    return ad[:120] or "dosya"


def klasor_adi_mi(ad):
    return isinstance(ad, str) and 0 < len(ad) <= 200 and ad not in (".", "..") and not re.search(r"[/\\\x00-\x1f]", ad)


def goreli_yol_mu(g):
    """Dökümdeki yol klasörün içinde kalıyor mu? ('..', mutlak yol, boş parça kabul edilmez)"""
    return isinstance(g, str) and 0 < len(g) <= 4000 and "\x00" not in g and not g.startswith("/") \
        and all(p not in ("", ".", "..") for p in g.split("/"))


def klasor_olc(kok, bitis=None):
    """(bayt, dosya sayısı); bağlantılar izlenmez. Süre dolarsa (None, None)."""
    bayt = sayi = 0
    for d, alt, dosyalar in os.walk(kok):
        if bitis and time.time() > bitis:
            return None, None
        for ad in dosyalar:
            try:
                st = os.lstat(os.path.join(d, ad))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                bayt += st.st_size
                sayi += 1
    return bayt, sayi


def klasor_dokumu(kok):
    """Klasörün içindekiler: alt klasörler, dosyalar [yol, bayt, değişme zamanı, izin] ve klasör içi bağlantılar."""
    dizinler, dosyalar, baglar = [], [], []
    for d, alt, adlar in os.walk(kok):
        g = os.path.relpath(d, kok).replace(os.sep, "/")
        on = "" if g == "." else g + "/"
        for ad in list(alt) + adlar:
            yol = os.path.join(d, ad)
            try:
                st = os.lstat(yol)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                hedef = os.readlink(yol)
                # yalnızca klasörün içini gösteren göreli bağlantılar taşınır
                ic = os.path.normpath(os.path.join(os.path.dirname(on + ad), hedef))
                if not os.path.isabs(hedef) and not ic.startswith("..") and len(hedef) < 1000:
                    baglar.append([on + ad, hedef])
            elif stat.S_ISDIR(st.st_mode):
                dizinler.append(on + ad)
            elif stat.S_ISREG(st.st_mode):
                dosyalar.append([on + ad, st.st_size, int(st.st_mtime), st.st_mode & 0o777])
    return {"dizinler": dizinler, "dosyalar": dosyalar, "baglar": baglar, "toplam": sum(x[1] for x in dosyalar)}


def boyut_yazisi(b):
    return "%.1f GB" % (b / 1e9) if b >= 1e9 else "%d MB" % max(1, round(b / 1e6))


ACILIS_NO = secrets.token_hex(4)          # programın bu çalışmasının kimliği: durum sıra numaraları bununla birlikte anlamlıdır


class AktarimHatasi(Exception):
    pass


def yerel_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def _saat(gun, s):
    h, m = s.split(":")
    return datetime(gun.year, gun.month, gun.day, int(h), int(m))


def gunun_saatleri(program, gun):
    """O günün (dersler, kapanış saati). Saatleri farklı bir günse (ör. Cuma) o güne özel program geçerlidir."""
    oz = (program.get("oz") or {}).get(str(gun.isoweekday()))
    if isinstance(oz, dict) and oz.get("d"):
        return oz["d"], oz.get("kp") or program.get("kp")
    return program.get("d", []), program.get("kp")


def olaylar(program, gun):
    """O güne ait (an, tür) listesi. tür: 'kilit' (ders bitişi) | 'kapat' (kapanış saati)"""
    o = []
    if not program:
        return o
    try:
        dersler, kapanis = gunun_saatleri(program, gun)
        if program.get("tk") and gun.isoweekday() in program.get("g", []):
            for d in dersler:
                o.append((_saat(gun, d[1]), "kilit"))
        if kapanis:
            o.append((_saat(gun, kapanis), "kapat"))
    except Exception:
        return []
    return sorted(o)


def ders_bilgisi(program, simdi):
    """Kilit ekranındaki sayaç için: şu an ders varsa bitişini, yoksa (bir saat içindeyse) sıradaki dersin başlangıcını verir."""
    try:
        if not program or simdi.isoweekday() not in program.get("g", []):
            return None
        dersler = sorted((_saat(simdi, x[0]), _saat(simdi, x[1])) for x in gunun_saatleri(program, simdi)[0])
        for bas, bit in dersler:
            if bas <= simdi < bit:
                return {"t": "biter", "an": int(bit.timestamp())}
            if simdi < bas:
                return {"t": "baslar", "an": int(bas.timestamp())} if (bas - simdi).total_seconds() <= 3600 else None
    except Exception:
        pass
    return None


class KaliciBaglanti:
    """Veritabanına açık tutulan tek bağlantı. Sık yoklamada her seferinde yeniden bağlanmayı (ve boşa
    harcanan internet kotasını) önler. Vekil sunucu kullanılan ağlarda devre dışı kalır."""

    def __init__(self, taban):
        u = urllib.parse.urlparse(taban)
        self.https = u.scheme == "https"
        self.sunucu = u.netloc
        self.c = None
        try:
            vekil = urllib.request.getproxies().get(u.scheme)
            self.kullanilabilir = not vekil or bool(urllib.request.proxy_bypass(u.hostname))
        except Exception:
            self.kullanilabilir = True

    def kapat(self):
        try:
            if self.c:
                self.c.close()
        except Exception:
            pass
        self.c = None

    def al(self, yol):
        """GET; JSON döndürür. Hata olursa bir kez yeniden bağlanıp dener, yine olmazsa istisna atar."""
        if not self.kullanilabilir:
            raise IOError("vekil")
        for deneme in (0, 1):
            try:
                if self.c is None:
                    sinif = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
                    self.c = sinif(self.sunucu, timeout=8)
                self.c.request("GET", yol, headers={"Connection": "keep-alive"})
                r = self.c.getresponse()
                govde = r.read()
                if r.status != 200:
                    raise IOError("durum %s" % r.status)
                if (r.getheader("Connection") or "").lower() == "close" or r.version < 11:
                    self.kapat()
                return json.loads(govde.decode() or "null")
            except Exception:
                self.kapat()
                if deneme:
                    raise


class Servis:
    def __init__(self):
        with open(AYAR, encoding="utf-8") as f:
            self.a = json.load(f)
        self.tid = self.a["id"]
        self.merkez = bool(self.a.get("sunucu"))  # True: ACB merkezi sunucusu, False: okulun Firebase veritabanı
        self.m_lisans = None                     # merkezi kipte: {"l": bool, "b": "YYYY-AA-GG"}
        self.m_son = 0                           # sunucudan işlenen son komut numarası
        self.m_ilk = True                        # açılıştaki ilk yanıtta eski komutlar atlanır
        self.m_ayar_no = 0
        self.m_kilit = threading.Lock()
        self.kilitli = True                      # açılışta her zaman kilitli
        self.qr = [secrets.token_hex(4), None]   # [güncel, önceki]
        self.qr_zaman = time.time()
        self.yn = secrets.token_hex(8)           # yönetici komutları için tek kullanımlık sayı
        self.oturum = None                       # tahtayı açan karekodun sayısı
        self.uyari = None                        # öğretmenin sesli uyarısı: {"id", "yol", "bitis"}
        self.sayac = None                        # geri sayım: {"id", "bitis", "tam", "kim"}
        self.duyuru = None                       # {"id", "metin", "acil", "bitis"}
        self.pano_sn = 10                        # teneffüs panosu: her görselin ekranda kalma süresi
        self.pano_istenen = []                   # sunucunun istediği görsellerin özetleri, sırayla
        self.pano = []                           # indirilmiş olanlar: [{"yol", "s"}]
        self.son_ders = None
        self.sg_sayi = None                      # bekleyen Pardus güncellemesi sayısı (None: henüz bakılmadı)
        self.sg_durum = ""                       # "", "denetleniyor", "indiriliyor", "kuruluyor", "bitti…", "hata…"
        self.sg_kuyruk = queue.Queue()
        self.sg_son_denetim = 0
        self.m_acil = ""                         # acil durum kodunun özeti (kodun kendisi tahtada tutulmaz)
        self.masaustu = None                     # oturumdaki kullanıcının masaüstü: (yol, uid, gid) — kilit ekranı bildirir
        self.klasorler = None                    # panele bir kez gönderilecek masaüstü klasör listesi
        self.paylasim = None                     # bu tahta kaynak: {"id","ad","anahtar","kok","dokum","bitis","son"}
        self.aktarim = None                      # bu tahta alıyor: {"id","r","ad","d","y","b","t","h","m"}
        self.aktar_is = None                     # alma iş parçacığı
        self.aktar_iptal = threading.Event()
        self.aktar_bekleyen = None               # masaüstü öğrenilince sürdürülecek kayıtlı iş
        try:
            with open(AKTARIM_KAYIT, encoding="utf-8") as f:
                kayit = json.load(f)
            if kayit.get("bitis", 0) > time.time():
                self.aktar_bekleyen = kayit
        except Exception:
            pass
        try:
            # Program güncelleme için yeniden başladıysa ve tahta o sırada açıktıysa dersi bölme: açık kal.
            with open(ACIK_KAL, encoding="utf-8") as f:
                ak = json.load(f)
            os.unlink(ACIK_KAL)
            if 0 <= time.time() - float(ak.get("z", 0)) < 900:
                self.kilitli = False
                self.oturum = ak.get("oturum")
        except Exception:
            pass
        self.yanlis = 0
        self.bekle = 0
        self.hata = ""
        self.ag = False
        self.program = None
        self.lisans = None
        self.gorsel = {"kilit": None, "duvar": None}   # {"yol":..., "s": sha}
        self.gorsel_belge = None
        self.indiriliyor = set()
        self.yayin = None                        # {"id","tur":"url"|"dosya","url"/"yol"}
        self.isler = []                          # kilit ekranı sürecine yaptırılacak işler
        self.son = datetime.now()
        self.son_komut = None
        self.istemciler = {}
        self.kuyruk = queue.Queue()
        self.indir_kuyruk = queue.Queue()
        self.uyan = threading.Event()
        self.guncelleme = ""                     # panelde görünen güncelleme durumu
        try:
            with open(VERI + "/guncelleme.json", encoding="utf-8") as f:
                g = json.load(f)
            if g.get("sonuc") != "tamam":
                self.guncelleme = f"{g.get('surum')}: {g.get('sonuc')}"
        except Exception:
            pass
        self.durum_gonder = True
        self.komut_cek = True
        self.yenile_iste = True
        self.baglanti = None if self.merkez else KaliciBaglanti(self.a["u"])
        for d in ("gorsel", "gelen", "video"):
            os.makedirs(os.path.join(VERI, d), exist_ok=True)
        if self.merkez:
            try:                                  # internet yokken son bilinen ders saatleri ve lisans geçerlidir
                with open(VERI + "/merkez.json", encoding="utf-8") as f:
                    m = json.load(f)
                self.program = m.get("program")
                self.m_lisans = m.get("lisans")
                if m.get("okul"):
                    self.a["okul"] = m["okul"]
                self.m_acil = str(m.get("acil") or "")
                self.pano_sn = int((m.get("pano") or {}).get("sn", 10))
                self.pano_istenen = [str(x) for x in (m.get("pano") or {}).get("sha", [])]
                self.pano_kur()
            except Exception:
                pass
        else:
            try:
                with open(VERI + "/program.json", encoding="utf-8") as f:
                    self.program_al(json.load(f), kaydet=False)
            except Exception:
                pass
            try:
                with open(VERI + "/lisans.txt", encoding="utf-8") as f:
                    self.lisans = lisans_dogrula(f.read(), self.a["u"])
            except Exception:
                pass
        try:
            with open(VERI + "/gorsel.json", encoding="utf-8") as f:
                g = json.load(f)
            for tur in ("kilit", "duvar"):
                if g.get(tur) and os.path.exists(g[tur]["yol"]):
                    self.gorsel[tur] = g[tur]
        except Exception:
            pass
        self.eski_videolari_sil()

    def eski_videolari_sil(self):
        try:
            for ad in os.listdir(VERI + "/video"):
                yol = os.path.join(VERI, "video", ad)
                if time.time() - os.path.getmtime(yol) > 7 * 86400:
                    os.unlink(yol)
        except Exception:
            pass

    # ---------- ağ ----------
    def url(self, yol):
        return f"{self.a['u'].rstrip('/')}/okul/{self.a['d']}/{yol}.json"

    def http(self, yol, metod="GET", veri=None, sure=10):
        govde = None if veri is None else json.dumps(veri).encode()
        istek = urllib.request.Request(self.url(yol), data=govde, method=metod,
                                       headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(istek, timeout=sure) as r:
            return json.loads(r.read().decode() or "null")

    def db_dosya(self, fid, sha):
        """Veritabanındaki parçalı dosyayı indirir, özetini doğrular."""
        if not re.fullmatch(r"[\w\-]{1,60}", str(fid)):
            raise ValueError("geçersiz dosya kimliği")
        m = self.http(f"dosya/{fid}/m")
        if not m or int(m.get("b", 0)) > DB_DOSYA_SINIR:
            raise ValueError("dosya yok ya da çok büyük")
        veri = b""
        for k in range(int(m["pc"])):
            veri += base64.b64decode(self.http(f"dosya/{fid}/p/{k}", sure=60))
            if len(veri) > DB_DOSYA_SINIR:
                raise ValueError("dosya çok büyük")
        if not esit(hashlib.sha256(veri).hexdigest(), sha):
            raise ValueError("dosya özeti tutmuyor")
        return veri

    # ---------- merkezi sunucu ----------
    def m_istek(self, yol, veri, sure):
        taban = self.a["sunucu"].rstrip("/")
        if not (taban.startswith("https://") or TEST):
            raise ValueError("sunucu adresi https olmalı")
        istek = urllib.request.Request(taban + yol, data=json.dumps(veri).encode(), method="POST",
                                       headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(istek, timeout=sure) as r:
            return json.loads(r.read().decode())

    def m_dinle_bir(self, bekle):
        """Sunucuya durumu bildirir, bekleyen komutları ve değişen ayarı alır."""
        kl = self.klasorler
        with self.m_kilit:
            son, ayar_no = self.m_son, self.m_ayar_no
            # Durum, sıra numarasıyla birlikte tek adımda alınır. İki bildirim aynı anda yoldaysa (uzun bekleme + anlık
            # bildirim) sunucu hangisinin daha yeni olduğunu bu numaradan anlar; eskisi yenisinin üstüne yazamaz.
            self.m_sira = getattr(self, "m_sira", 0) + 1
            durum = {"k": self.kilitli and self.etkin(), "y": bool(self.yayin), "v": SURUM,
                     "g": self.guncelleme, "ip": yerel_ip(), "sg": self.sg_sayi, "sd": self.sg_durum,
                     "ak": self.aktarim_ozeti(), "kl": kl, "ds": self.m_sira, "bs": ACILIS_NO}
        j = self.m_istek("/v1/t/dinle", {
            "id": self.tid, "anahtar": self.a["anahtar"], "son": son, "ayar": ayar_no, "bekle": bekle,
            "durum": durum}, bekle + 15)
        if kl is not None and self.klasorler is kl:
            self.klasorler = None                # liste panele ulaştı; yeniden istenene kadar gönderilmez
        with self.m_kilit:
            if self.m_ilk:
                # Tahta yeni açıldı: sunucuda bekleyen ESKİ komutlar (ör. dünkü "kapat") uygulanmaz.
                self.m_ilk = False
                self.m_son = int(j.get("no", 0))
            else:
                if int(j.get("no", 0)) < self.m_son:
                    self.m_son = 0               # sunucu yeniden başlamış, sayaç sıfırlanmış
                yeni_komut = False
                for k in j.get("komutlar", []):
                    if int(k.get("no", 0)) > self.m_son:
                        self.m_son = int(k["no"])
                        self.kuyruk.put(("m-komut", k))
                        yeni_komut = True
                if yeni_komut:
                    j["_islendi"] = threading.Event()
                    self.kuyruk.put(("m-islendi", j["_islendi"]))
            if isinstance(j.get("ayar"), dict) and j["ayar"].get("no") != self.m_ayar_no:
                self.m_ayar_no = j["ayar"].get("no", 0)
                self.kuyruk.put(("m-ayar", j["ayar"]))
        return j

    def m_ag(self, yeni):
        if yeni != self.ag:
            self.ag = yeni
            self.kuyruk.put(("yayinla",))

    def m_dinle(self):
        """Uzun beklemeli dinleme: komut gelince sunucu hemen yanıt verir."""
        red = 0
        while True:
            try:
                j = self.m_dinle_bir(0 if self.m_ilk else DINLE_SURE)
                self.m_ag(True)
                red = 0
                # Komut geldiyse (ör. "aç") uygulanmasını bekle: bir sonraki istek tahtanın YENİ durumunu taşısın.
                # Beklenmezse eski durum ("kilitli") anlık bildirimin ardından sunucuya ulaşıp doğru bilgiyi ezebilir.
                if j.get("_islendi") is not None:
                    j["_islendi"].wait(3)
            except urllib.error.HTTPError as h:
                # 401: sunucu bu tahtayı tanımıyor (panelden silinmiş ya da aynı adla başka tahta kurulmuş).
                # Üst üste üç kez olursa tahta kilitlenmeyi bırakır; yeniden kurulana kadar normal açılır.
                red = red + 1 if h.code == 401 else 0
                if red == 3:
                    self.kuyruk.put(("m-red",))
                self.m_ag(False)
                time.sleep(2 if TEST else (5 if red < 3 else 60))
            except Exception:
                self.m_ag(False)
                time.sleep(2 if TEST else 5)

    def m_bildir(self):
        """Tahtanın durumu değişince (açıldı, kilitlendi…) beklemeden sunucuya bildirir."""
        while True:
            self.uyan.wait(30)
            self.uyan.clear()
            if self.durum_gonder and not self.m_ilk:
                self.durum_gonder = False
                try:
                    self.m_dinle_bir(0)
                except Exception:
                    # bildirim sunucuya ulaşmadı (anlık ağ kesintisi): kaybolmasın, az sonra yeniden denensin
                    self.durum_gonder = True
                    time.sleep(1 if TEST else 2)
                    self.uyan.set()

    def anons_hazirla(self, d, ses, yinele, sn):
        """Sunucuda seslendirilmiş duyuruyu indirir; indirilemezse duyuru yalnızca yazılı gösterilir."""
        try:
            sha = str(ses.get("sha", ""))
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise ValueError("geçersiz özet")
            dizin = f"{VERI}/gorsel"
            os.makedirs(dizin, exist_ok=True)
            yol = f"{dizin}/anons-{sha[:16]}.wav"
            if not os.path.exists(yol):
                self.m_dosya(ses.get("fid"), sha, yol)
                os.chmod(yol, 0o644)
            for ad in os.listdir(dizin):         # eski anonslar birikmesin
                eski = os.path.join(dizin, ad)
                if ad.startswith("anons-") and eski != yol and time.time() - os.path.getmtime(eski) > 86400:
                    os.unlink(eski)
            d = dict(d, ses=yol, yinele=max(1, min(int(yinele), 3)))
            gunluk("Sesli duyuru -", d["metin"][:60])
        except Exception as h:
            gunluk("Sesli duyurunun sesi alınamadı, yalnızca yazı gösteriliyor:", h)
        d["bitis"] = time.time() + sn
        self.duyuru = d
        self.yayinla()

    def uyari_hazirla(self, x, n):
        """Öğretmenin seçtiği hazır sesli uyarı. Ses ilk kullanımda iner, sonra tahtada kalır."""
        try:
            sha, basla = str(x.get("sha", "")), time.time()
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise ValueError("geçersiz özet")
            dizin = f"{VERI}/gorsel"
            os.makedirs(dizin, exist_ok=True)
            yol = f"{dizin}/uyari-{sha[:16]}.wav"
            if not os.path.exists(yol):
                self.m_dosya(x.get("fid"), sha, yol)
                os.chmod(yol, 0o644)
            if self.kilitli or self.oturum != n or time.time() - basla > 15:
                return                           # bu arada ders bitti ya da internet çok yavaş: geç kalan uyarı çalınmaz
            gunluk("Sesli uyarı -", x.get("kim", ""))
            self.uyari = {"id": secrets.token_hex(4), "yol": yol, "bitis": time.time() + 6}
            self.yayinla()
        except Exception as h:
            gunluk("Sesli uyarı çalınamadı:", h)

    def m_dosya(self, fid, sha, hedef):
        """Sunucudaki dosyayı diske indirir, özetini doğrular."""
        if not re.fullmatch(r"[\w\-]{1,80}", str(fid)):
            raise ValueError("geçersiz dosya kimliği")
        taban = self.a["sunucu"].rstrip("/")
        if not (taban.startswith("https://") or TEST):
            raise ValueError("sunucu adresi https olmalı")
        adres = f"{taban}/v1/t/dosya/{fid}?" + urllib.parse.urlencode({"id": self.tid, "anahtar": self.a["anahtar"]})
        gecici, ozet, toplam = hedef + ".indiriliyor", hashlib.sha256(), 0
        try:
            with urllib.request.urlopen(adres, timeout=60) as r, open(gecici, "wb") as f:
                while True:
                    parca = r.read(256 * 1024)
                    if not parca:
                        break
                    toplam += len(parca)
                    if toplam > MERKEZ_DOSYA_SINIR:
                        raise ValueError("dosya çok büyük")
                    ozet.update(parca)
                    f.write(parca)
            if not esit(ozet.hexdigest(), str(sha)):
                raise ValueError("dosya özeti tutmuyor")
            os.replace(gecici, hedef)
        finally:
            if os.path.exists(gecici):
                os.unlink(gecici)

    def dosya_indir(self, fid, sha, hedef):
        if self.merkez:
            self.m_dosya(fid, sha, hedef)
        else:
            with open(hedef, "wb") as f:
                f.write(self.db_dosya(fid, sha))

    def m_ayar_al(self, a):
        """Sunucudan gelen okul ayarı: lisans, ders saatleri, görseller."""
        onceki = self.etkin()
        self.m_lisans = {"l": bool(a.get("lisans")), "b": str(a.get("bitis", ""))}
        if a.get("program") != self.program:
            self.program = a.get("program")
            gunluk("Program güncellendi")
        self.m_acil = str(a.get("acil") or "")
        pano = a.get("pano") if isinstance(a.get("pano"), dict) else {}
        try:
            self.pano_sn = max(5, min(int(pano.get("sn", 10)), 120))
        except Exception:
            self.pano_sn = 10
        istenen = [e for e in pano.get("liste", []) if isinstance(e, dict) and re.fullmatch(r"[0-9a-f]{64}", str(e.get("sha", "")))][:12]
        self.pano_istenen = [e["sha"] for e in istenen]
        for e in istenen:
            if not os.path.exists(self.pano_yolu(e["sha"])) and ("pano", e["sha"]) not in self.indiriliyor:
                self.indiriliyor.add(("pano", e["sha"]))
                self.indir_kuyruk.put(("gorsel", "pano", e))
        if self.pano_kur():
            self.yayinla()
        if a.get("okul") and a["okul"] != self.a.get("okul"):
            self.a["okul"] = str(a["okul"])       # okulun adı sunucuda değişmişse kilit ekranında da değişir
            self.yayinla()
        try:
            with open(VERI + "/merkez.json", "w", encoding="utf-8") as f:
                json.dump({"program": self.program, "lisans": self.m_lisans, "okul": self.a.get("okul", ""), "acil": self.m_acil,
                           "pano": {"sn": self.pano_sn, "sha": self.pano_istenen}}, f)
        except Exception:
            pass
        for tur in ("kilit", "duvar"):
            kayit, simdiki = (a.get("gorsel") or {}).get(tur), self.gorsel[tur]
            if not kayit or not kayit.get("fid"):
                if simdiki:
                    self.gorsel[tur] = None
                    self.gorsel_kaydet()
                    self.yayinla()
            elif not simdiki or simdiki["s"] != kayit["sha"]:
                if (tur, kayit["sha"]) not in self.indiriliyor:
                    self.indiriliyor.add((tur, kayit["sha"]))
                    self.indir_kuyruk.put(("gorsel", tur, kayit))
        if self.etkin() != onceki:
            gunluk("Lisans:", "geçerli" if self.etkin() else "geçersiz", "bitiş", self.m_lisans["b"])
            self.degisti()

    def pano_yolu(self, sha):
        return f"{VERI}/gorsel/pano-{sha[:12]}.jpg"

    def pano_kur(self):
        """İstenen sıradaki, diske inmiş görsellerden panoyu kurar. Değiştiyse True döner."""
        yeni = [{"yol": self.pano_yolu(sha), "s": sha} for sha in self.pano_istenen if os.path.exists(self.pano_yolu(sha))]
        degisti = yeni != self.pano
        self.pano = yeni
        return degisti

    def duyuru_komutu(self, e, x):
        if e == "duyuru":
            metin = re.sub(r"\s+", " ", str(x.get("metin", ""))).strip()[:300]
            if not metin:
                return
            try:
                sn = max(10, min(int(x.get("sn", 60)), 1800))
            except Exception:
                sn = 60
            d = {"id": secrets.token_hex(4), "metin": metin, "acil": bool(x.get("acil")), "bitis": time.time() + sn}
            ses = x.get("ses")
            if isinstance(ses, dict) and not d["acil"] and self.a.get("sunucu"):
                # sesli duyuru: ses dosyası inince yazı ve ses birlikte başlar
                threading.Thread(target=self.anons_hazirla, args=(d, ses, x.get("yinele", 2), sn), daemon=True).start()
                return
            self.duyuru = d
            gunluk("ACİL DURUM YAYINI" if self.duyuru["acil"] else "Duyuru", "-", metin[:60])
        else:
            self.duyuru = None
        self.yayinla()

    def m_komut(self, k):
        e = str(k.get("e", ""))
        x = k.get("x") if isinstance(k.get("x"), dict) else {}
        if x.get("kim"):                       # öğretmenden gelen komut: tahtanın başında olduğunu karekod sayısı kanıtlar
            n = str(x.get("n", ""))
            if not self.etkin():
                return
            if e == "ac" and n and n in self.qr:
                gunluk("Açan:", x["kim"])
                self.ac(n)
            elif e == "kilitle" and self.oturum and n == self.oturum:
                gunluk("Kilitleyen:", x["kim"])
                self.kilitle()
            elif self.oturum and n == self.oturum and not self.kilitli:
                # Aşağıdakiler yalnızca tahtayı o an açmış olan öğretmenden kabul edilir.
                if e == "dosya" and x.get("fid"):
                    gunluk("Dosya gönderen:", x["kim"])
                    self.indir_kuyruk.put(("dosya", dict(x, ac=True)))
                elif e == "baglanti" and re.fullmatch(r"https?://[^\s<>\"']{3,2000}", str(x.get("url", ""))):
                    gunluk("Bağlantı gönderen:", x["kim"])
                    self.is_ekle({"tur": "baglanti", "url": str(x["url"])})
                elif e in ("sayac", "sayac-dur", "sayac-ekle"):
                    self.sayac_komutu(e, x, x["kim"])
                elif e == "uyari" and x.get("fid"):
                    threading.Thread(target=self.uyari_hazirla, args=(x, n), daemon=True).start()
            return
        if e in YONETICI_KOMUTLARI:
            if not self.etkin() and e not in ("yenile", "guncelle"):
                return
            self.yonetici_komutu(e, x)

    def akis(self):
        """Firebase canlı akışı: komut değişince anında haber verir."""
        while True:
            try:
                istek = urllib.request.Request(self.url(f"tahta/{self.tid}/komut"),
                                               headers={"Accept": "text/event-stream"})
                with urllib.request.urlopen(istek, timeout=45) as r:
                    olay = None
                    while True:
                        s = r.readline()
                        if not s:
                            break
                        s = s.decode("utf-8", "replace").strip()
                        if s.startswith("event:"):
                            olay = s[6:].strip()
                        elif s.startswith("data:") and olay in ("put", "patch"):
                            self.komut_cek = True
                            self.uyan.set()
            except Exception:
                pass
            time.sleep(5)

    def periyodik(self):
        t_durum = t_komut = t_program = 0
        while True:
            simdi = time.time()
            if self.durum_gonder or simdi - t_durum > 30:
                self.durum_gonder = False
                t_durum = simdi
                try:
                    self.http(f"tahta/{self.tid}/durum", "PATCH", {
                        "ad": self.a["ad"], "k": self.kilitli and self.etkin(), "n": self.yn, "y": bool(self.yayin),
                        "l": self.etkin(), "g": self.guncelleme,
                        "ip": yerel_ip(), "s": {".sv": "timestamp"}, "v": SURUM})
                    yeni = True
                except Exception:
                    yeni = False
                if yeni != self.ag:
                    self.ag = yeni
                    self.kuyruk.put(("yayinla",))
            # Canlı akış okul ağında gecikebilir ya da sessizce kopabilir. Bu yüzden tahta kilitliyken
            # (öğretmenin karekod okutmasını beklerken) komut 4 saniyede bir ayrıca yoklanır.
            # Sık yoklama yalnızca okul saatlerinde yapılır; gece açık unutulan tahta internet kotasını yemesin.
            okul_saati = 7 <= datetime.now().hour < 19
            aralik = 4 if (self.kilitli and self.etkin() and (okul_saati or TEST)) else 20
            if self.komut_cek or simdi - t_komut > aralik:
                self.komut_cek = False
                t_komut = simdi
                yol = urllib.parse.urlparse(self.url(f"tahta/{self.tid}/komut")).path
                try:
                    try:
                        veri = self.baglanti.al(yol)
                    except Exception:
                        veri = self.http(f"tahta/{self.tid}/komut")
                    self.kuyruk.put(("komut", veri))
                except Exception:
                    pass
            if self.yenile_iste or simdi - t_program > 60:
                self.yenile_iste = False
                t_program = simdi
                try:
                    self.kuyruk.put(("lisans", self.http("lisans")))
                    self.kuyruk.put(("program", self.http("program")))
                    self.kuyruk.put(("gorsel", self.http("gorsel")))
                except Exception:
                    pass
            self.uyan.wait(1)
            self.uyan.clear()

    def isci(self):
        """Dosya indirmeleri ana döngüyü bekletmesin diye ayrı iş parçacığı."""
        while True:
            is_ = self.indir_kuyruk.get()
            try:
                if is_[0] == "guncelle":
                    self.guncelle()
                    continue
                if is_[0] == "gorsel":
                    _, hedef, e = is_
                    yol = f"{VERI}/gorsel/{hedef}-{e['sha'][:12]}.jpg"
                    self.dosya_indir(e["fid"], e["sha"], yol)
                    self.kuyruk.put(("gorsel-hazir", hedef, e["sha"], yol))
                else:
                    tur, x = is_
                    ad = guvenli_ad(x.get("ad", "dosya"))
                    if tur == "video":
                        yol = f"{VERI}/video/{x['sha'][:12]}-{ad}"
                    else:
                        yol = f"{VERI}/gelen/{secrets.token_hex(4)}-{ad}"
                    self.dosya_indir(x["fid"], x["sha"], yol)
                    self.kuyruk.put((tur + "-hazir", yol, ad, bool(x.get("ac"))))
            except Exception as h:
                gunluk("İndirme hatası:", h)
                if is_[0] == "guncelle":
                    self.guncelleme_durum("hata: " + str(h)[:80])
                if is_[0] == "gorsel":
                    self.kuyruk.put(("gorsel-hata", is_[1], is_[2].get("sha")))

    # ---------- uzaktan güncelleme ----------
    def guncelleme_durum(self, metin):
        self.guncelleme = metin
        gunluk("Güncelleme:", metin or "bitti")
        self.durum_gonder = True
        self.uyan.set()

    def site_indir(self, adres):
        if not (adres.startswith("https://") or TEST):
            raise ValueError("güncelleme yalnızca https adresinden alınır")
        with urllib.request.urlopen(urllib.request.Request(adres, headers={"Cache-Control": "no-cache"}), timeout=30) as r:
            veri = r.read(8 * 1024 * 1024 + 1)
        if len(veri) > 8 * 1024 * 1024:
            raise ValueError("dosya beklenenden büyük")
        return veri

    def guncelle(self):
        """Panelin bulunduğu siteden imzalı sürümü indirir, doğrular ve kurulumu ayrı bir birimde başlatır."""
        taban = self.a["p"].split("#")[0].split("?")[0].rsplit("/", 1)[0] + "/tahta/"
        self.guncelleme_durum("denetleniyor")
        v, neden = surum_listesi_coz(json.loads(self.site_indir(taban + "liste.json").decode("utf-8")), SURUM)
        if not v:
            self.guncelleme_durum("" if neden == "zaten güncel" else "hata: " + neden)
            return
        self.guncelleme_durum("indiriliyor")
        dizin = os.path.join(VERI, "guncelleme-" + guvenli_ad(v["surum"]))
        subprocess.call(["rm", "-rf", dizin])
        os.makedirs(dizin)
        for f in v["dosyalar"]:
            veri = self.site_indir(taban + urllib.parse.quote(f["ad"]))
            if not esit(hashlib.sha256(veri).hexdigest(), f["sha"]):
                raise ValueError("dosya özeti tutmuyor: " + f["ad"])
            yol = os.path.join(dizin, f["ad"])
            with open(yol, "wb") as h:
                h.write(veri)
            os.chmod(yol, 0o755 if f.get("calisir") else 0o644)
        for f in v["dosyalar"]:                      # bozuk bir Python dosyası kurulmadan yakalansın
            if f["ad"].endswith(".py"):
                with open(os.path.join(dizin, f["ad"]), encoding="utf-8") as h:
                    compile(h.read(), f["ad"], "exec")
        self.guncelleme_durum("kuruluyor")
        komut = ["systemd-run", "--unit=acb-tahta-guncelle-%d" % int(time.time()), "--collect",
                 "/usr/bin/python3", os.path.join(dizin, "guncelle.py"), v["surum"]]
        if not self.kilitli:
            try:
                with open(ACIK_KAL, "w", encoding="utf-8") as h:
                    json.dump({"z": time.time(), "oturum": self.oturum}, h)
            except Exception:
                pass
        if TEST:
            with open(os.path.join(VERI, "guncelleme-komutu.json"), "w") as h:
                json.dump(komut, h)
            return
        subprocess.Popen(komut)

    # ---------- durum ----------
    def qr_yenile(self):
        self.qr = [secrets.token_hex(4), self.qr[0]]
        self.qr_zaman = time.time()

    def etkin(self):
        """Geçerli lisans yoksa program devre dışıdır: tahta kilitlenmez, normal açılır."""
        if self.merkez:
            m = self.m_lisans
            if not m or not m.get("l"):
                return False
            try:
                return date.today() <= date.fromisoformat(m["b"]) + timedelta(days=LISANS_EK_SURE)
            except Exception:
                return False
        return lisans_gecerli(self.lisans)

    def lisans_al(self, metin):
        v = lisans_dogrula(metin, self.a["u"]) if metin else None
        if not v or v == self.lisans:
            return           # geçersiz/boş gelirse eldeki geçerli lisans korunur
        if self.lisans and v["b"] < self.lisans["b"]:
            return           # daha erken biten bir lisans, eldeki lisansın yerini alamaz
        onceki = self.etkin()
        self.lisans = v
        gunluk("Lisans:", v.get("o", ""), "bitiş", v["b"])
        try:
            with open(VERI + "/lisans.txt", "w", encoding="utf-8") as f:
                f.write(str(metin).strip())
        except Exception:
            pass
        if self.etkin() != onceki:
            self.degisti()

    def okul_adi(self):
        if self.merkez:
            return str(self.a.get("okul") or "")
        return str((self.lisans or {}).get("o") or "")

    def durum(self):
        return {"k": self.kilitli and self.etkin(), "ad": self.a["ad"], "okul": self.okul_adi(), "ag": self.ag, "hata": self.hata,
                "p": self.a["p"], "v": SURUM,
                "qr": (f"{self.a['p'].rstrip('/')}/o.html" if self.merkez else self.a["p"]) + f"#t={self.tid}&n={self.qr[0]}",
                "bekle": max(0, int(self.bekle - time.time())),
                "gorsel": self.gorsel["kilit"], "duvar": self.gorsel["duvar"],
                "yayin": self.yayin, "isler": self.isler, "sayac": self.sayac, "uyari": self.uyari, "duyuru": self.duyuru,
                "pano": {"sn": self.pano_sn, "liste": self.pano}, "ders": self.son_ders, "sistem": self.sg_suruyor()}

    def yayinla(self):
        veri = (json.dumps(self.durum()) + "\n").encode()
        for s in list(self.istemciler):
            try:
                s.sendall(veri)
            except Exception:
                self.kapat_istemci(s)

    def degisti(self):
        self.durum_gonder = True
        self.uyan.set()
        self.yayinla()

    def ac(self, nonce=None):
        self.kilitli = False
        self.oturum = nonce
        self.yanlis = 0
        self.hata = ""
        self.qr = [secrets.token_hex(4), None]
        self.qr_zaman = time.time()
        gunluk("AÇILDI")
        self.degisti()

    def sayac_komutu(self, e, x, kim=""):
        if e == "sayac":
            try:
                sn = int(x.get("sn", 0))
            except Exception:
                sn = 0
            if not 5 <= sn <= 4 * 3600:
                return
            self.sayac = {"id": secrets.token_hex(4), "bitis": time.time() + sn, "tam": bool(x.get("tam", True)), "kim": kim}
            gunluk("Geri sayım:", sn, "sn", kim or "yönetici")
        elif e == "sayac-ekle" and self.sayac:
            self.sayac = dict(self.sayac, id=secrets.token_hex(4), bitis=max(self.sayac["bitis"], time.time()) + 60)
        elif e == "sayac-dur":
            self.sayac = None
        self.yayinla()

    def kilitle(self):
        self.uyari = None
        if self.sayac and self.sayac.get("kim"):
            self.sayac = None                    # öğretmenin başlattığı sayaç, tahta kilitlenince biter
        self.kilitli = True
        self.oturum = None
        self.hata = ""
        self.qr = [secrets.token_hex(4), None]
        self.qr_zaman = time.time()
        gunluk("KİLİTLENDİ")
        self.degisti()

    # ---------- Pardus sistem güncellemeleri ----------
    def sg_suruyor(self):
        return self.sg_durum in ("indiriliyor", "kuruluyor")

    def sg_bildir(self, durum):
        self.sg_durum = durum
        gunluk("Sistem güncellemesi:", durum)
        self.durum_gonder = True
        self.uyan.set()
        self.kuyruk.put(("yayinla",))

    def sg_calistir(self, komut, sure):
        """Paket komutunu çalıştırır; çıktısı günlük dosyasına eklenir. (kod, son satırlar) döner.

        Gerçek tahtada komut ayrı bir systemd biriminde koşar: bu servis yeniden başlasa bile paket kurulumu yarıda kalmaz."""
        kabuk = "export DEBIAN_FRONTEND=noninteractive LC_ALL=C; { " + komut + "; } >> " + shlex.quote(SISTEM_GUNLUK) + " 2>&1"
        tam = ["/bin/sh", "-c", kabuk] if TEST else ["systemd-run", "--quiet", "--collect", "--wait", "--unit=acb-sistem-guncelle", "/bin/sh", "-c", kabuk]
        try:
            kod = subprocess.run(tam, timeout=sure, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        except subprocess.TimeoutExpired:
            kod = 124
        except Exception:
            kod = 127
        try:
            with open(SISTEM_GUNLUK, encoding="utf-8", errors="replace") as f:
                son = [l.strip() for l in f.read().splitlines() if l.strip()][-3:]
        except Exception:
            son = []
        return kod, son

    def sg_say(self):
        """Bekleyen güncelleme sayısı: paket listesini yeniler, kurulacakları sayar (hiçbir şey kurmaz)."""
        apt = " ".join(["apt-get"] + APT_SECENEK)
        self.sg_calistir(f"echo '== {time.strftime('%F %T')} liste yenileniyor'; {apt} update", 900)
        try:
            r = subprocess.run(["apt-get", "-s", "upgrade", "--with-new-pkgs"], capture_output=True, text=True, timeout=300,
                               env=dict(os.environ, LC_ALL="C"))
            self.sg_sayi = sum(1 for l in r.stdout.splitlines() if l.startswith("Inst ")) if r.returncode == 0 else None
        except Exception:
            self.sg_sayi = None
        self.sg_son_denetim = time.time()
        return self.sg_sayi

    def sg_isci(self):
        """Sistem güncelleme işlerini sırayla yürütür. Tahta açıldıktan 10 dakika sonra ve sonra günde bir kez kendiliğinden denetler."""
        ilk = time.time() + (5 if TEST else 600)
        while True:
            try:
                is_ = self.sg_kuyruk.get(timeout=30)
            except queue.Empty:
                is_ = None
                if not TEST and time.time() > ilk and time.time() - self.sg_son_denetim > 86400 and not paket_isi_var():
                    is_ = ("denetle", "")
            if not is_:
                continue
            try:
                if is_[0] == "denetle":
                    onceki = self.sg_durum
                    self.sg_bildir("denetleniyor")
                    n = self.sg_say()
                    if n is None:
                        self.sg_bildir("hata: güncelleme listesi alınamadı")
                    else:
                        self.sg_bildir(onceki if onceki.startswith("bitti, yeniden") else "")
                    continue
                sonra = is_[1]
                try:
                    open(SISTEM_GUNLUK, "w").close()
                except Exception:
                    pass
                if not TEST:
                    time.sleep(secrets.randbelow(90))        # tahtalar aynı anda indirip okul internetini boğmasın
                apt = " ".join(["apt-get", "-y"] + APT_SECENEK)
                self.sg_bildir("indiriliyor")
                self.sg_calistir(f"echo '== {time.strftime('%F %T')} başladı'; apt-get {' '.join(APT_SECENEK)} update", 900)
                kod, son = self.sg_calistir(f"{apt} -d upgrade --with-new-pkgs", 3600)      # yalnızca indirir; yarıda kesilmesi zararsızdır
                if kod != 0:
                    self.sg_bildir("hata: indirilemedi" + (" (" + son[-1][:80] + ")" if son else ""))
                    continue
                self.sg_bildir("kuruluyor")
                kod, son = self.sg_calistir(f"dpkg --configure -a; {apt} upgrade --with-new-pkgs && {apt} -f install", 5400)
                self.sg_say()
                if kod != 0:
                    self.sg_bildir("hata: kurulum tamamlanamadı" + (" (" + son[-1][:80] + ")" if son else ""))
                    continue
                yeniden = os.path.exists("/var/run/reboot-required") and not TEST
                self.sg_bildir("bitti, yeniden başlatılmalı" if yeniden and not sonra else "bitti")
                if sonra in ("kapat", "yeniden"):
                    self.kuyruk.put(("guc", sonra))
            except Exception as h:
                self.sg_bildir("hata: " + str(h)[:80])

    def guc(self, eylem):
        gunluk("GÜÇ:", eylem)
        if TEST:
            return
        def yap():
            # Sistem güncellemesi ya da klasör aktarımı sürüyorsa bitmesini bekle (en çok 2 saat).
            bitis = time.time() + 7200
            while (paket_isi_var() or self.sg_suruyor() or self.aktarim_suruyor()) and time.time() < bitis:
                time.sleep(10)
            subprocess.Popen(["systemctl", "poweroff" if eylem == "kapat" else "reboot"])
        threading.Thread(target=yap, daemon=True).start()

    def yayin_baslat(self, y):
        y["id"] = secrets.token_hex(4)
        self.yayin = y
        gunluk("YAYIN:", y.get("url") or y.get("yol"))
        self.degisti()

    def yayin_bitir(self):
        if self.yayin:
            self.yayin = None
            gunluk("YAYIN BİTTİ")
            self.degisti()

    def is_ekle(self, is_):
        is_["id"] = secrets.token_hex(4)
        self.isler.append(is_)
        self.yayinla()

    # ---------- komutlar ----------
    def yonetici_komutu(self, e, x):
        if e == "kilitle":
            self.kilitle()
        elif e == "ac":
            self.ac()
        elif e in ("kapat", "yeniden"):
            self.kilitle()
            self.guc(e)
        elif e == "yenile":
            self.yenile_iste = True
            self.m_ayar_no = 0
            self.durum_gonder = True
            self.uyan.set()
        elif e == "guncelle":
            if self.sg_suruyor():
                gunluk("Program güncellemesi ertelendi: sistem güncellemesi sürüyor")
            else:
                self.indir_kuyruk.put(("guncelle",))
        elif e == "klasorler":
            threading.Thread(target=self.klasorleri_listele, daemon=True).start()
        elif e == "dagit-sun":
            threading.Thread(target=self.paylasim_ac, args=(x,), daemon=True).start()
        elif e == "dagit-al":
            self.aktarim_baslat(x)
        elif e == "dagit-iptal":
            self.aktarim_iptal()
        elif e == "sistem-denetle":
            if not self.sg_suruyor() and self.sg_durum != "denetleniyor":
                self.sg_kuyruk.put(("denetle", ""))
        elif e == "sistem-guncelle":
            if not self.sg_suruyor():
                sonra = str(x.get("sonra", ""))
                self.sg_kuyruk.put(("guncelle", sonra if sonra in ("kapat", "yeniden") else ""))
        elif e == "durdur":
            self.yayin_bitir()
        elif e in ("sayac", "sayac-dur"):
            self.sayac_komutu(e, x)
        elif e in ("duyuru", "duyuru-kapat"):
            self.duyuru_komutu(e, x)
        elif e == "dosya":
            self.indir_kuyruk.put(("dosya", x))
        elif e == "video":
            if str(x.get("url", "")).startswith(("http://", "https://")):
                self.yayin_baslat({"tur": "url", "url": x["url"]})
            elif x.get("yerel"):
                yol = os.path.join(VERI, "video", guvenli_ad(x["yerel"]))
                if os.path.exists(yol):
                    self.yayin_baslat({"tur": "dosya", "yol": yol})
            elif x.get("fid"):
                self.indir_kuyruk.put(("video", x))

    def isle_komut(self, k):
        if not isinstance(k, dict):
            return
        ham = json.dumps(k, sort_keys=True)
        if ham == self.son_komut:
            return
        self.son_komut = ham
        e, n, i, xs = str(k.get("e", "")), str(k.get("n", "")), str(k.get("i", "")), str(k.get("x", ""))
        mesaj = f"{e}|{self.tid}|{n}|{xs}"
        if e in YONETICI_KOMUTLARI:
            if not n or n != self.yn or not esit(i, imza(self.a["ta"], mesaj)):
                return
            self.yn = secrets.token_hex(8)     # aynı komut tekrar kullanılamaz
            self.durum_gonder = True
            self.uyan.set()
            if not self.etkin() and e not in ("yenile", "guncelle"):
                return                         # lisans yokken yalnızca "yenile" ve "guncelle" işlenir
            try:
                x = json.loads(xs) if xs else {}
            except Exception:
                return
            self.yonetici_komutu(e, x)
        elif e == "ac-o":
            if n and n in self.qr and esit(i, imza(self.a["os"], mesaj)):
                self.ac(n)
        elif e == "kilitle-o":
            if self.oturum and n == self.oturum and esit(i, imza(self.a["os"], mesaj)):
                self.kilitle()

    def kod_dene(self, kod):
        if not self.kilitli or time.time() < self.bekle:
            return
        for n in self.qr:
            if not n:
                continue
            for anahtar in ((self.a["kod_anahtari"],) if self.merkez else (self.a["os"], self.a["ta"])):
                if esit(kod, kod_uret(anahtar, self.tid, n)):
                    self.ac(n)
                    return
        if self.merkez and not self.ag and self.m_acil and esit(hashlib.sha256(f"{self.tid}:{kod}".encode()).hexdigest(), self.m_acil):
            # Acil durum kodu: yalnızca sunucuya ulaşılamıyorken geçerlidir (internet ya da sunucu kesikken tahta açılabilsin).
            gunluk("ACİL DURUM KODUYLA AÇILDI")
            self.ac(self.qr[0])
            return
        self.yanlis += 1
        self.hata = "Kod hatalı"
        if self.yanlis >= YANLIS_SINIR:
            self.yanlis = 0
            self.bekle = time.time() + BEKLEME
            self.qr_yenile()
            self.hata = "Çok fazla hatalı deneme"
        self.yayinla()

    def _imzali(self, p):
        return isinstance(p, dict) and "v" in p and esit(p.get("i", ""), imza(self.a["pa"], p["v"]))

    def program_al(self, p, kaydet=True):
        if not self._imzali(p):
            return
        yeni = json.loads(p["v"])
        if yeni == self.program:
            return
        self.program = yeni
        gunluk("Program güncellendi")
        if kaydet:
            try:
                with open(VERI + "/program.json", "w", encoding="utf-8") as f:
                    json.dump(p, f)
            except Exception:
                pass

    def gorsel_kaydet(self):
        try:
            with open(VERI + "/gorsel.json", "w", encoding="utf-8") as f:
                json.dump(self.gorsel, f)
        except Exception:
            pass

    def gorsel_al(self, p):
        """İmzalı görsel belgesi: {"kilit":[{fid,sha,t}], "duvar":[...]}; bu tahtaya uyan SON kayıt geçerlidir."""
        if not self._imzali(p) or p["v"] == self.gorsel_belge:
            return
        try:
            v = json.loads(p["v"])
        except Exception:
            return
        tamam = True
        for tur in ("kilit", "duvar"):
            kayit = None
            for e in v.get(tur, []):
                if e.get("t") == "*" or (isinstance(e.get("t"), list) and self.tid in e["t"]):
                    kayit = e
            if kayit is None:
                continue
            simdiki = self.gorsel[tur]
            if not kayit.get("fid"):
                if simdiki:
                    self.gorsel[tur] = None
                    self.gorsel_kaydet()
                    self.yayinla()
            elif not simdiki or simdiki["s"] != kayit["sha"]:
                tamam = False
                if (tur, kayit["sha"]) not in self.indiriliyor:
                    self.indiriliyor.add((tur, kayit["sha"]))
                    self.indir_kuyruk.put(("gorsel", tur, kayit))
        if tamam:
            self.gorsel_belge = p["v"]

    def zaman_kontrol(self, simdi):
        """self.son ile simdi arasına düşen ders bitişlerinde kilitler, kapanış saatinde kapatır."""
        if self.duyuru and time.time() > self.duyuru["bitis"]:
            self.duyuru = None
            self.yayinla()
        ders = ders_bilgisi(self.program, simdi)
        if ders != self.son_ders:                # ders başladı/bitti: kilit ekranındaki sayaç değişir
            self.son_ders = ders
            self.yayinla()
        if self.sayac and time.time() > self.sayac["bitis"] + 20:
            self.sayac = None                    # süre bitti uyarısı 20 sn göründü, sayaç kapanır
            self.yayinla()
        if simdi < self.son:
            self.son = simdi
        for an, tur in olaylar(self.program, simdi.date()):
            if self.son < an <= simdi:
                if not self.etkin():
                    continue
                if tur == "kilit" and not self.kilitli:
                    self.kilitle()
                elif tur == "kapat" and (simdi - an).total_seconds() < 300:
                    if not self.kilitli:
                        self.kilitle()
                    self.guc("kapat")
        self.son = simdi

    def olay_isle(self, o):
        tur = o[0]
        if tur == "komut":
            self.isle_komut(o[1])
        elif tur == "m-islendi":
            o[1].set()
        elif tur == "m-komut":
            self.m_komut(o[1])
        elif tur == "m-ayar":
            self.m_ayar_al(o[1])
        elif tur == "m-red":
            gunluk("Sunucu bu tahtayı tanımıyor: kayıt silinmiş. Tahta kilitlenmeyecek; yeniden kurulmalı.")
            self.m_lisans = {"l": False, "b": ""}
            try:
                with open(VERI + "/merkez.json", "w", encoding="utf-8") as f:
                    json.dump({"program": self.program, "lisans": self.m_lisans, "okul": self.a.get("okul", ""), "acil": self.m_acil}, f)
            except Exception:
                pass
            self.degisti()
        elif tur == "lisans":
            self.lisans_al(o[1])
        elif tur == "program":
            self.program_al(o[1])
        elif tur == "gorsel":
            self.gorsel_al(o[1])
        elif tur == "yayinla":
            self.yayinla()
        elif tur == "guc":
            self.guc(o[1])
        elif tur == "gorsel-hazir":
            _, hedef, sha, yol = o
            self.indiriliyor.discard((hedef, sha))
            if hedef == "pano":
                if self.pano_kur():
                    self.yayinla()
                return
            self.gorsel[hedef] = {"yol": yol, "s": sha}
            self.gorsel_kaydet()
            gunluk("Görsel güncellendi:", hedef)
            self.yayinla()
        elif tur == "gorsel-hata":
            self.indiriliyor.discard((o[1], o[2]))
            if self.merkez:                      # bir dakika sonra ayarı yeniden iste, indirme tekrar denensin
                def yeniden():
                    self.m_ayar_no = 0
                    self.durum_gonder = True
                    self.uyan.set()
                threading.Timer(3 if TEST else 60, yeniden).start()
        elif tur == "dosya-hazir":
            self.is_ekle({"tur": "dosya", "yol": o[1], "ad": o[2], "ac": len(o) > 3 and bool(o[3])})
        elif tur == "video-hazir":
            self.yayin_baslat({"tur": "dosya", "yol": o[1]})
        elif tur == "yuklendi":      # okul ağından gelen büyük dosya
            if o[1] == "dosya":
                self.is_ekle({"tur": "dosya", "yol": o[2], "ad": o[3]})

    # ---------- okul ağından büyük dosya alma ----------
    def yukleme_sunucusu(self):
        servis = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"        # çok dosyalı klasörlerde her dosya için yeniden bağlanılmasın
            timeout = 120

            def setup(self):
                BaseHTTPRequestHandler.setup(self)
                try:                             # küçük dosyalarda başlık ve gövde arasında 40 ms beklenmesin
                    self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass

            def log_message(self, *a):
                pass

            def basliklar(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "PUT, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "content-type")
                self.send_header("Access-Control-Allow-Private-Network", "true")

            def yanit(self, kod, veri):
                b = json.dumps(veri).encode()
                self.send_response(kod)
                self.basliklar()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_OPTIONS(self):
                self.send_response(204)
                self.basliklar()
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                # Tahtadan tahtaya klasör dağıtımı: yalnızca paylaşım açıkken ve anahtarı bilen tahtaya, salt okunur.
                p = servis.paylasim
                m = re.fullmatch(r"/dagit/([\w\-]{20,80})/(liste|d/(\d{1,9}))", urllib.parse.urlparse(self.path).path)
                if not m or not p or time.time() > p["bitis"] or not esit(m.group(1), p["anahtar"]):
                    return self.duz(404, b"yok")
                p["son"] = time.time()
                if m.group(2) == "liste":
                    return self.duz(200, json.dumps(dict(p["dokum"], ad=p["ad"], id=p["id"])).encode(), "application/json")
                no = int(m.group(3))
                if no >= len(p["dokum"]["dosyalar"]):
                    return self.duz(404, b"yok")
                goreli, boyut = p["dokum"]["dosyalar"][no][:2]
                try:
                    fd = os.open(os.path.join(p["kok"], goreli), os.O_RDONLY | os.O_NOFOLLOW)
                except OSError:
                    return self.duz(409, b"degisti")
                with os.fdopen(fd, "rb") as f:
                    st = os.fstat(f.fileno())
                    if not stat.S_ISREG(st.st_mode) or st.st_size != boyut:
                        return self.duz(409, b"degisti")     # döküm çıkarıldıktan sonra dosya değişmiş
                    bas = 0
                    a = re.fullmatch(r"bytes=(\d+)-", self.headers.get("Range", "") or "")
                    if a:
                        bas = int(a.group(1))
                        if bas > boyut:
                            return self.duz(416, b"aralik")
                    self.send_response(206 if a else 200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(boyut - bas))
                    if a:
                        self.send_header("Content-Range", "bytes %d-%d/%d" % (bas, boyut - 1, boyut))
                    self.end_headers()
                    f.seek(bas)
                    kalan = boyut - bas
                    while kalan > 0:
                        parca = f.read(min(kalan, 1 << 20))
                        if not parca:
                            self.close_connection = True
                            return
                        try:
                            self.wfile.write(parca)
                        except OSError:              # alan tahta bağlantıyı kapattı (kapandı, iptal edildi)
                            self.close_connection = True
                            return
                        kalan -= len(parca)
                        p["son"] = time.time()
                        if TEST and os.environ.get("ACB_TEST_YAVAS"):
                            time.sleep(float(os.environ["ACB_TEST_YAVAS"]))     # denemede yarıda kesme senaryoları için

            def duz(self, kod, govde, tur="text/plain"):
                self.send_response(kod)
                self.send_header("Content-Type", tur)
                self.send_header("Content-Length", str(len(govde)))
                self.end_headers()
                self.wfile.write(govde)

            def do_PUT(self):
                u = urllib.parse.urlparse(self.path)
                s = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
                try:
                    boyut = int(self.headers.get("Content-Length", "-1"))
                except ValueError:
                    boyut = -1
                ad, tur, n = s.get("ad", ""), s.get("tur", "dosya"), s.get("n", "")
                mesaj = f"yukle|{servis.tid}|{n}|{ad}|{boyut}"
                if u.path != "/yukle" or boyut < 0 or not n or n != servis.yn \
                        or not esit(s.get("i", ""), imza(servis.a["ta"], mesaj)):
                    self.close_connection = True
                    return self.yanit(403, {"hata": "yetkisiz"})
                servis.yn = secrets.token_hex(8)
                servis.durum_gonder = True
                servis.uyan.set()
                ad = guvenli_ad(ad)
                if tur == "video":
                    yol = os.path.join(VERI, "video", ad)
                else:
                    tur = "dosya"
                    yol = os.path.join(VERI, "gelen", secrets.token_hex(4) + "-" + ad)
                kalan = boyut
                try:
                    with open(yol + ".kismi", "wb") as f:
                        while kalan > 0:
                            parca = self.rfile.read(min(kalan, 1 << 20))
                            if not parca:
                                break
                            f.write(parca)
                            kalan -= len(parca)
                    if kalan:
                        raise IOError("eksik veri")
                    os.replace(yol + ".kismi", yol)
                except Exception as h:
                    try:
                        os.unlink(yol + ".kismi")
                    except Exception:
                        pass
                    self.close_connection = True
                    return self.yanit(500, {"hata": str(h)})
                gunluk("Ağdan dosya alındı:", ad)
                servis.kuyruk.put(("yuklendi", tur, yol, ad))
                self.yanit(200, {"ad": ad})

        class Kapi(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass                             # yarıda kopan bağlantılar günlüğü doldurmasın

        try:
            Kapi(("0.0.0.0", PORT), H).serve_forever()
        except Exception as h:
            gunluk("Dosya alma kapısı açılamadı:", h)

    # ---------- tahtadan tahtaya klasör dağıtımı ----------
    def masaustu_al(self, s, yol):
        """Kilit ekranı (oturumdaki kullanıcı) masaüstünün yerini bildirir; kullanıcının kimliğini soket verir."""
        try:
            _, uid, gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            yol = os.path.realpath(str(yol))
            if not os.path.isdir(yol):
                return
            if uid != 0 and not TEST:
                ev = os.path.realpath(pwd.getpwuid(uid).pw_dir)
                if not (yol + os.sep).startswith(ev + os.sep):
                    return                       # masaüstü kullanıcının kendi ev dizininde olmalı
            self.masaustu = (yol, uid, gid)
        except Exception as h:
            gunluk("Masaüstü öğrenilemedi:", h)
            return
        if self.aktar_bekleyen:                  # program yeniden başlamadan önce süren iş
            kayit, self.aktar_bekleyen = self.aktar_bekleyen, None
            if kayit.get("r") == "sun":
                threading.Thread(target=self.paylasim_ac, args=(kayit["x"], kayit["bitis"]), daemon=True).start()
            else:
                self.aktarim_baslat(kayit["x"])

    def aktarim_kaydet(self, r=None, x=None, bitis=None):
        try:
            if r is None:
                if os.path.exists(AKTARIM_KAYIT):
                    os.unlink(AKTARIM_KAYIT)
            else:
                with open(AKTARIM_KAYIT + ".yeni", "w", encoding="utf-8") as f:
                    json.dump({"r": r, "x": x, "bitis": bitis}, f)
                os.chmod(AKTARIM_KAYIT + ".yeni", 0o600)
                os.replace(AKTARIM_KAYIT + ".yeni", AKTARIM_KAYIT)
        except Exception:
            pass

    def aktarim_bildir(self):
        self.durum_gonder = True
        self.uyan.set()

    def aktarim_ozeti(self):
        if self.aktarim:
            return dict(self.aktarim)
        p = self.paylasim
        if p:
            if time.time() > p["bitis"]:
                self.paylasim = None
                self.aktarim_kaydet()
                return None
            return {"id": p["id"], "r": "sun", "ad": p["ad"], "d": "paylasiyor", "y": 0, "b": 0, "t": p["dokum"]["toplam"], "h": 0, "m": ""}
        return None

    def aktarim_suruyor(self):
        """Tahta klasör alıyor ya da az önce başka tahtaya veriyorsa kapanma/yeniden başlatma bekletilir."""
        a, p = self.aktarim, self.paylasim
        return bool((a and a["d"] in ("hazirlaniyor", "iniyor")) or (p and time.time() - p["son"] < 120))

    def klasorleri_listele(self):
        if not self.masaustu:
            self.klasorler = {"l": [], "h": "Tahtada oturum açık değil; masaüstü okunamadı."}
            return self.aktarim_bildir()
        kok, liste, bitis = self.masaustu[0], [], time.time() + 25
        try:
            for ad in sorted(os.listdir(kok), key=str.lower):
                yol = os.path.join(kok, ad)
                if ad.startswith(".") or os.path.islink(yol) or not os.path.isdir(yol) or not klasor_adi_mi(ad):
                    continue
                b, n = klasor_olc(yol, bitis)
                liste.append({"ad": ad, "b": b or 0, "n": n or 0})
                if len(liste) == 40:
                    break
            self.klasorler = {"l": liste, "h": ""}
        except Exception as h:
            self.klasorler = {"l": [], "h": "Masaüstü okunamadı: %s" % h}
        self.aktarim_bildir()

    def paylasim_ac(self, x, bitis=None):
        """Bu tahta kaynak: masaüstündeki klasörü okul ağındaki diğer tahtalara (anahtarı bilenlere) okutur."""
        try:
            ad, anahtar = x.get("ad"), str(x.get("anahtar", ""))
            if not self.masaustu or not klasor_adi_mi(ad) or not re.fullmatch(r"[\w\-]{20,80}", anahtar):
                return
            kok = os.path.join(self.masaustu[0], ad)
            if os.path.islink(kok) or not os.path.isdir(kok):
                return
            dokum = klasor_dokumu(kok)
            bitis = bitis or time.time() + DAGIT_SURE
            self.paylasim = {"id": str(x.get("id", ""))[:16], "ad": ad, "anahtar": anahtar, "kok": kok, "dokum": dokum,
                             "bitis": bitis, "son": 0}
            self.aktarim_kaydet("sun", {"id": x.get("id"), "ad": ad, "anahtar": anahtar}, bitis)
            gunluk("Klasör paylaşılıyor:", ad, "-", len(dokum["dosyalar"]), "dosya,", boyut_yazisi(dokum["toplam"]))
            self.aktarim_bildir()
        except Exception as h:
            gunluk("Klasör paylaşılamadı:", h)

    def aktarim_iptal(self):
        self.aktar_iptal.set()
        self.aktar_bekleyen = None
        if self.paylasim:
            gunluk("Klasör paylaşımı kapatıldı:", self.paylasim["ad"])
            self.paylasim = None
        if not (self.aktar_is and self.aktar_is.is_alive()):
            self.aktarim = None
        self.aktarim_kaydet()
        self.aktarim_bildir()

    def aktarim_baslat(self, x):
        if self.aktar_is and self.aktar_is.is_alive():
            if self.aktarim and self.aktarim.get("id") == str(x.get("id", ""))[:16]:
                return                           # aynı iş zaten sürüyor
            self.aktar_iptal.set()
            self.aktar_is.join(15)
        self.aktar_iptal = threading.Event()
        self.aktar_is = threading.Thread(target=self.aktarim_al, args=(x, self.aktar_iptal), daemon=True)
        self.aktar_is.start()

    def aktarim_al(self, x, iptal):
        """Bu tahta alıyor: klasörü kaynak tahtadan okul ağı üzerinden çeker. Kesilirse kaldığı yerden sürer."""
        a = {"id": str(x.get("id", ""))[:16], "r": "al", "ad": str(x.get("ad", ""))[:200], "d": "hazirlaniyor",
             "y": 0, "b": 0, "t": 0, "h": 0, "m": ""}
        self.aktarim = a

        def bitir(durum, mesaj=""):
            a["d"], a["m"], a["h"] = durum, mesaj, 0
            if durum == "bitti":
                a["y"] = 100
            self.aktarim_kaydet()
            gunluk("Klasör aktarımı:", a["ad"], "-", durum, mesaj)
            self.aktarim_bildir()

        try:
            ad, anahtar, ip = x.get("ad"), str(x.get("anahtar", "")), str(x.get("ip", ""))
            port = int(x.get("port", 0))
            if not (klasor_adi_mi(ad) and re.fullmatch(r"[\w\-]{20,80}", anahtar)
                    and re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip) and 0 < port < 65536):
                return bitir("hata", "Geçersiz aktarım bilgisi.")
            if not self.masaustu:
                # oturum henüz açılmadı: kilit ekranı bağlanınca sürdürülür
                self.aktar_bekleyen = {"r": "al", "x": x, "bitis": time.time() + DAGIT_SURE}
                self.aktarim_kaydet("al", x, self.aktar_bekleyen["bitis"])
                a["m"] = "Tahtada oturum açılması bekleniyor."
                return self.aktarim_bildir()
            masa, uid, gid = self.masaustu
            kok = os.path.join(masa, ad)
            self.aktarim_kaydet("al", x, time.time() + DAGIT_SURE)
            self.aktarim_bildir()
            son_iyi, son_bildirim, olcum, kapali = time.time(), 0, [time.time(), 0], False
            bos_tur = 0                          # bağlantı kurulduğu hâlde tek dosya bile tamamlanamayan art arda deneme sayısı

            def sahiplen(yol):
                try:
                    os.lchown(yol, uid, gid)
                except OSError:
                    pass

            def icinde(yol):
                """Yazılacak yer gerçekten hedef klasörün içinde mi? (bağlantı ile dışarı çıkılmasın)"""
                return (os.path.realpath(os.path.dirname(yol)) + os.sep).startswith(os.path.realpath(kok) + os.sep) \
                    or os.path.realpath(os.path.dirname(yol)) == os.path.realpath(kok)

            def ilerleme(zorla=False):
                nonlocal son_bildirim
                simdi = time.time()
                if simdi - olcum[0] >= 2:
                    a["h"] = int((a["b"] - olcum[1]) / (simdi - olcum[0]))
                    olcum[0], olcum[1] = simdi, a["b"]
                a["y"] = min(99, int(a["b"] * 100 / a["t"])) if a["t"] else 0
                if zorla or simdi - son_bildirim >= (1 if TEST else 4):
                    son_bildirim = simdi
                    self.aktarim_bildir()

            while True:
                if iptal.is_set():
                    return bitir("iptal")
                bag, liste_alindi = None, False
                try:
                    bag = http.client.HTTPConnection(ip, port, timeout=30)
                    bag.request("GET", "/dagit/%s/liste" % anahtar)
                    y = bag.getresponse()
                    govde = y.read()
                    if y.status == 404:
                        # kaynak tahta paylaşımı henüz açmamış olabilir (büyük klasörün dökümü zaman alır): beklenir
                        kapali = True
                        raise IOError("paylaşım henüz açık değil")
                    if y.status != 200:
                        raise IOError("liste alınamadı: %d" % y.status)
                    kapali = False
                    try:
                        dokum = json.loads(govde.decode("utf-8"))
                        dosyalar = [(str(d[0]), int(d[1]), int(d[2]), int(d[3])) for d in dokum["dosyalar"]]
                        dokum["baglar"] = [(str(b[0]), str(b[1])) for b in dokum["baglar"]]
                        gecerli = all(goreli_yol_mu(g) for g in dokum["dizinler"]) \
                            and all(goreli_yol_mu(d[0]) and d[1] >= 0 for d in dosyalar) \
                            and all(goreli_yol_mu(b[0]) for b in dokum["baglar"])
                    except (ValueError, KeyError, TypeError, IndexError):
                        gecerli = False
                    if not gecerli:
                        return bitir("hata", "Kaynak tahtadan gelen liste geçersiz.")
                    son_iyi, liste_alindi = time.time(), True
                    # zaten tam olan dosyalar atlanır (yarıda kalan aktarım buradan sürer)
                    tam = set()
                    for no, (g, boyut, zaman, izin) in enumerate(dosyalar):
                        try:
                            st = os.lstat(os.path.join(kok, g))
                            if stat.S_ISREG(st.st_mode) and st.st_size == boyut and int(st.st_mtime) == zaman:
                                tam.add(no)
                        except OSError:
                            pass
                    a["t"] = sum(d[1] for d in dosyalar)
                    a["b"] = sum(dosyalar[no][1] for no in tam)
                    olcum[1] = a["b"]
                    gereken = a["t"] - a["b"]
                    bos = shutil.disk_usage(masa).free
                    if bos < gereken + 200 * 1024 * 1024:
                        return bitir("hata", "Tahtada yeterli boş yer yok: %s gerekli, %s boş." % (boyut_yazisi(gereken), boyut_yazisi(bos)))
                    if os.path.islink(kok):
                        return bitir("hata", "Masaüstünde aynı adlı bir kısayol var.")
                    os.makedirs(kok, exist_ok=True)
                    sahiplen(kok)
                    for g in dokum["dizinler"]:
                        yol = os.path.join(kok, g)
                        if not icinde(yol) or os.path.islink(yol):
                            return bitir("hata", "Hedef klasörde beklenmeyen bir kısayol var: " + g)
                        os.makedirs(yol, exist_ok=True)
                        sahiplen(yol)
                    a["d"] = "iniyor"
                    ilerleme(True)
                    for no, (g, boyut, zaman, izin) in enumerate(dosyalar):
                        if iptal.is_set():
                            return bitir("iptal")
                        if no in tam:
                            continue
                        yol = os.path.join(kok, g)
                        if not icinde(yol):
                            return bitir("hata", "Hedef klasörde beklenmeyen bir kısayol var: " + g)
                        parca = yol + PARCA_EKI
                        bas = 0
                        try:
                            st = os.lstat(parca)
                            if stat.S_ISREG(st.st_mode) and st.st_size <= boyut:
                                bas = st.st_size
                            else:
                                os.unlink(parca)
                        except OSError:
                            pass
                        if bas < boyut or boyut == 0:
                            bag.request("GET", "/dagit/%s/d/%d" % (anahtar, no), headers={"Range": "bytes=%d-" % bas} if bas else {})
                            y = bag.getresponse()
                            if y.status == 409:
                                y.read()
                                return bitir("hata", "Kaynak klasör aktarım sırasında değişti. Dağıtımı yeniden başlatın.")
                            if y.status == 404:
                                y.read()
                                kapali = True
                                raise IOError("paylaşım kapandı")
                            if y.status not in (200, 206):
                                raise IOError("dosya alınamadı: %d" % y.status)
                            if y.status == 200:
                                bas = 0
                            fd = os.open(parca, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (0 if bas else os.O_TRUNC), 0o600)
                            with os.fdopen(fd, "r+b" if bas else "wb") as f:
                                f.seek(bas)
                                a["b"] += bas
                                while True:
                                    veri = y.read(1 << 20)
                                    if not veri:
                                        break
                                    f.write(veri)
                                    a["b"] += len(veri)
                                    son_iyi = time.time()
                                    ilerleme()
                                    if iptal.is_set():
                                        a["b"] -= f.tell()
                                        return bitir("iptal")
                                yazilan = f.tell()
                            if yazilan != boyut:
                                a["b"] -= yazilan
                                raise IOError("eksik veri")
                        else:
                            a["b"] += boyut
                        if os.path.islink(yol) or os.path.isdir(yol):
                            return bitir("hata", "Hedefte aynı adlı bir klasör ya da kısayol var: " + g)
                        os.chmod(parca, int(izin) & 0o777)
                        os.utime(parca, (zaman, zaman))
                        sahiplen(parca)
                        os.replace(parca, yol)
                        bos_tur = 0
                    for g, hedef in dokum["baglar"]:
                        yol = os.path.join(kok, g)
                        ic = os.path.normpath(os.path.join(os.path.dirname(g), str(hedef)))
                        if os.path.isabs(str(hedef)) or ic.startswith("..") or not icinde(yol) or os.path.lexists(yol):
                            continue
                        os.symlink(str(hedef), yol)
                        sahiplen(yol)
                    return bitir("bitti")
                except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as h:
                    if isinstance(h, OSError) and h.errno in (28, 30, 13):     # yer kalmadı / salt okunur / izin yok
                        return bitir("hata", "Tahtaya yazılamadı: %s" % h.strerror)
                    bos_tur += 1 if liste_alindi else 0
                    if bos_tur >= (3 if TEST else 30):
                        return bitir("hata", "Aktarım tamamlanamadı (%s). Dağıtımı yeniden başlatın." % h)
                    if time.time() - son_iyi > DAGIT_SABIR:
                        if kapali:
                            return bitir("hata", "Kaynak tahtadaki paylaşım kapalı. Dağıtımı yeniden başlatın.")
                        return bitir("hata", "Kaynak tahtaya ulaşılamadı. Kaynak tahta açık mı, iki tahta aynı okul ağında mı?")
                    a["m"], a["h"] = ("Kaynak tahtanın hazırlanması bekleniyor…" if kapali else "Bağlantı koptu, yeniden deneniyor…"), 0
                    ilerleme(True)
                    iptal.wait(1 if TEST else (3 if kapali else 8))
                    a["m"] = ""
                finally:
                    if bag:
                        try:
                            bag.close()
                        except Exception:
                            pass
        except Exception as h:
            bitir("hata", "Beklenmeyen hata: %s" % h)

    # ---------- kilit ekranı ile konuşma ----------
    def kapat_istemci(self, s):
        self.istemciler.pop(s, None)
        try:
            self.sel.unregister(s)
        except Exception:
            pass
        s.close()

    def ekran_mesaji(self, m):
        if "kod" in m:
            self.kod_dene(str(m["kod"])[:12])
        elif "bitti" in m:
            for is_ in list(self.isler):
                if is_["id"] == m["bitti"]:
                    self.isler.remove(is_)
                    if is_.get("yol", "").startswith(os.path.join(VERI, "gelen") + os.sep):
                        try:
                            os.unlink(is_["yol"])
                        except Exception:
                            pass
        elif "duyuru_kapat" in m:
            # Tahta açıkken öğretmen "Tamam"a basabilir; kilitli tahtada duyuruyu yalnızca yönetici kaldırır.
            if self.duyuru and self.duyuru["id"] == m["duyuru_kapat"] and not self.kilitli:
                self.duyuru = None
                self.yayinla()
        elif "sayac_kapat" in m:
            if self.sayac and self.sayac["id"] == m["sayac_kapat"]:
                self.sayac = None
                self.yayinla()
        elif "yayin_bitti" in m:
            if self.yayin and self.yayin["id"] == m["yayin_bitti"]:
                self.yayin_bitir()

    def calis(self):
        os.makedirs(os.path.dirname(SOKET), exist_ok=True)
        if os.path.exists(SOKET):
            os.unlink(SOKET)
        sunucu = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sunucu.bind(SOKET)
        os.chmod(SOKET, 0o666)
        sunucu.listen(8)
        sunucu.setblocking(False)
        self.sel = selectors.DefaultSelector()
        self.sel.register(sunucu, selectors.EVENT_READ)
        agi_dinleyenler = (self.m_dinle, self.m_bildir) if self.merkez else (self.akis, self.periyodik)
        for hedef in agi_dinleyenler + (self.isci, self.yukleme_sunucusu, self.sg_isci):
            threading.Thread(target=hedef, daemon=True).start()
        gunluk(f"ACB Tahta servisi {SURUM} başladı: {self.a['ad']} ({self.tid})", "- merkezi sunucu" if self.merkez else "- Firebase")
        son_saniye = 0
        while True:
            for anahtar, _ in self.sel.select(0.3):
                s = anahtar.fileobj
                if s is sunucu:
                    c, _ = sunucu.accept()
                    c.setblocking(False)
                    self.istemciler[c] = b""
                    self.sel.register(c, selectors.EVENT_READ)
                    try:
                        c.sendall((json.dumps(self.durum()) + "\n").encode())
                    except Exception:
                        self.kapat_istemci(c)
                    continue
                try:
                    veri = s.recv(4096)
                except Exception:
                    veri = b""
                if not veri:
                    self.kapat_istemci(s)
                    continue
                tampon = self.istemciler.get(s, b"") + veri
                *satirlar, tampon = tampon.split(b"\n")
                self.istemciler[s] = tampon[-4096:]
                for satir in satirlar:
                    try:
                        m = json.loads(satir.decode())
                        if "masaustu" in m:
                            self.masaustu_al(s, m["masaustu"])
                        else:
                            self.ekran_mesaji(m)
                    except Exception:
                        pass
            while True:
                try:
                    o = self.kuyruk.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.olay_isle(o)
                except Exception as h:
                    gunluk("Olay hatası:", h)
            t = time.time()
            if t - son_saniye >= 1:
                son_saniye = t
                self.zaman_kontrol(datetime.now())
                if self.kilitli and t - self.qr_zaman > QR_SURE:
                    self.qr_yenile()
                    self.yayinla()
                elif self.kilitli and self.bekle and self.bekle - t > -2:
                    self.yayinla()   # geri sayımı güncelle


if __name__ == "__main__":
    try:
        Servis().calis()
    except KeyboardInterrupt:
        sys.exit(0)
