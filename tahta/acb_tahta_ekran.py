#!/usr/bin/env python3
# ACB Tahta - kilit ekranı ve oturum yardımcısı (oturum açan kullanıcıyla çalışır; sır tutmaz)
# Görevleri: kilit ekranını göstermek, duvar kâğıdını ayarlamak, gelen dosyayı masaüstüne koymak, video oynatmak.
import os, re, json, math, socket, time, shutil, signal, subprocess, threading
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Gdk, GLib, GdkPixbuf, Pango

try:
    import qrcode
except ImportError:
    qrcode = None

SURUM = "0.12.0"
SOKET = os.environ.get("ACB_SOKET", "/run/acb-tahta/soket")


def diskteki_surum():
    """Diskteki kilit ekranı dosyasının sürümü (uzaktan güncellemeden sonra çalışandan farklı olabilir)."""
    try:
        with open(os.path.abspath(__file__), encoding="utf-8") as f:
            m = re.search(r'^SURUM = "([^"]+)"', f.read(), re.M)
        return m.group(1) if m else SURUM
    except Exception:
        return SURUM
ONBELLEK = os.path.join(os.path.expanduser("~"), ".cache", "acb-tahta")
VIDEO_UZANTI = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".mpg", ".mpeg")
RESIM_UZANTI = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")

CSS = b"""
#kok { background-color: #10202e; }
#kart { background-color: rgba(16, 32, 46, 0.90); border-radius: 18px; padding: 22px; }
#baslik { color: #ffffff; font-weight: bold; }
#saat { color: #ffffff; font-weight: bold; }
#ust { background-color: rgba(16, 32, 46, 0.88); padding: 14px 36px; }
#okul { color: #ffffff; font-weight: bold; }
#tahta { color: #9fb8cc; }
#tarih { color: #9fb8cc; }
#aciklama { color: #d6e2ec; }
#goster { background-color: #000000; }
#ders { color: #ffd166; font-weight: bold; }
#duyuru { background-color: rgba(16, 32, 46, 0.97); }
#duyuruacil { background-color: #b3261e; }
#duyuruyazi { color: #ffffff; font-weight: bold; }
#duyurubaslik { color: #ffd166; font-weight: bold; }
#sayac { background-color: #10202e; }
#sayacbitti { background-color: #b3261e; }
#sayacyazi { color: #ffffff; font-weight: bold; }
#sayackose { background-color: transparent; }
#sayackutu { background-color: rgba(16, 32, 46, 0.90); border-radius: 26px; border: 2px solid rgba(255, 255, 255, 0.28); padding: 4px 10px 4px 22px; }
#sayackutu.son { border-color: #ffd166; }
#sayackutu.son #sayacyazi { color: #ffd166; }
#sayackutu.bitti { background-color: rgba(179, 38, 30, 0.96); border-color: rgba(255, 255, 255, 0.6); }
#sayackutu.bitti #sayacyazi { color: #ffffff; }
button.carpi { background-image: none; background-color: transparent; border: none; box-shadow: none; color: #9fb8cc; padding: 2px 8px; }
button.kapat { background-image: none; background-color: rgba(30, 58, 82, 0.92); color: #ffffff;
               border: 1px solid #315a7c; border-radius: 12px; font-weight: bold; padding: 10px 22px; }
#girilen { color: #ffffff; font-weight: bold; letter-spacing: 12px; }
#hata { color: #ff8a80; }
#ag { color: #7f97aa; }
#numara { background-color: #2f80c9; color: #ffffff; font-weight: bold; border-radius: 999px; padding: 4px 18px; }
#adim { color: #ffffff; }
button.tus { background-image: none; background-color: #1e3a52; color: #ffffff;
             border: 1px solid #315a7c; border-radius: 12px; font-weight: bold; }
button.tus:active { background-color: #2f6fa3; }
"""


GUN_ADLARI = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
AY_ADLARI = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")


def tarih_yazisi(t=None):
    t = t or time.localtime()
    return f"{t.tm_mday} {AY_ADLARI[t.tm_mon - 1]} {t.tm_year}, {GUN_ADLARI[t.tm_wday]}"


def font(punto):
    f = Pango.FontDescription()
    f.set_size(int(punto * Pango.SCALE))
    return f


def masaustu():
    try:
        d = subprocess.check_output(["xdg-user-dir", "DESKTOP"], timeout=5).decode().strip()
        if d and os.path.isdir(d):
            return d
    except Exception:
        pass
    ev = os.path.expanduser("~")
    for ad in ("Masaüstü", "Desktop"):
        if os.path.isdir(os.path.join(ev, ad)):
            return os.path.join(ev, ad)
    return ev


def duvar_ayarla(yol):
    """Duvar kâğıdını ayarlar (yol None ise varsayılana döner). GNOME, Cinnamon ve MATE denenir."""
    semalar = (("org.gnome.desktop.background", ("picture-uri", "picture-uri-dark"), True),
               ("org.cinnamon.desktop.background", ("picture-uri",), True),
               ("org.mate.background", ("picture-filename",), False))
    for sema, anahtarlar, uri in semalar:
        for a in anahtarlar:
            try:
                if yol:
                    komut = ["gsettings", "set", sema, a, ("file://" + yol) if uri else yol]
                else:
                    komut = ["gsettings", "reset", sema, a]
                subprocess.call(komut, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            except Exception:
                pass
        if yol:
            try:
                subprocess.call(["gsettings", "set", sema, "picture-options", "zoom"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            except Exception:
                pass


def ekran_koruyucu_kilidini_kapat():
    """Şifresiz açılış seçildiyse tahta boşta kalınca da şifre sormasın."""
    if not os.path.exists("/opt/acb-tahta/sifresiz"):
        return
    for sema in ("org.gnome.desktop.screensaver", "org.cinnamon.desktop.screensaver", "org.mate.screensaver"):
        try:
            subprocess.call(["gsettings", "set", sema, "lock-enabled", "false"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except Exception:
            pass


def youtube_adresi(adres, panel=""):
    """YouTube bağlantısını, videoyu kendiliğinden ve ekranı doldurarak oynatan adrese çevirir.
    Panel sitesindeki oynat.html sayfası videoyu gömülü oynatır; video gömülmeye kapalıysa kendisi
    YouTube'un normal sayfasına geçer. Panel adresi bilinmiyorsa doğrudan normal sayfa açılır.
    YouTube bağlantısı değilse None döner."""
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)([\w\-]{6,20})", adres)
    if not m:
        return None
    kimlik = m.group(1)
    z = re.search(r"[?&#](?:t|start)=(\d+)", adres)
    basla = z.group(1) if z else ""
    if panel.startswith("https://"):
        taban = panel.split("#")[0].split("?")[0].rsplit("/", 1)[0] + "/"
        return f"{taban}oynat.html?v={kimlik}" + (f"&t={basla}" if basla else "")
    return f"https://www.youtube.com/watch?v={kimlik}&autoplay=1" + (f"&t={basla}s" if basla else "")


def oynatici_komutu(y):
    """(komut, izlenebilir) döndürür. izlenebilir: süreç kapanınca yayın bitti sayılabilir mi."""
    profil = f"/tmp/acb-tahta-yayin-{os.getuid()}"
    if y.get("tur") == "dosya":
        hedef = y["yol"]
        video = True
    else:
        hedef = y.get("url", "")
        m = youtube_adresi(hedef, y.get("p", ""))
        if m:
            hedef = m
        video = (not m) and hedef.split("?")[0].lower().endswith(VIDEO_UZANTI)
    if video:
        if shutil.which("mpv"):
            return (["mpv", "--fs", "--ontop", "--no-osc", "--no-input-default-bindings", "--no-input-cursor",
                     "--really-quiet", "--volume=100", hedef], True)
        if shutil.which("vlc"):
            return (["vlc", "--fullscreen", "--play-and-exit", "--no-video-title-show", hedef], True)
        if y.get("tur") == "dosya":
            return (["xdg-open", hedef], False)
    for t in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        if shutil.which(t):
            return ([t, "--kiosk", "--no-first-run", "--no-default-browser-check", "--disable-infobars",
                     "--autoplay-policy=no-user-gesture-required", "--password-store=basic",
                     "--user-data-dir=" + profil, hedef], True)
    for t in ("firefox", "firefox-esr"):
        if shutil.which(t):
            os.makedirs(profil + "-ff", exist_ok=True)
            return ([t, "--kiosk", "--new-instance", "--profile", profil + "-ff", hedef], True)
    return (["xdg-open", hedef], False)


# ---------- tahta kilitlenince oynayan video ve sesi duraklatma ----------
KENDI_SESLERIMIZ = ("canberra-gtk-play", "paplay")
SUSTURULAN = os.path.join(ONBELLEK, "susturulan.json")
ONARIM_BITIS = 1814389200          # 1 Temmuz 2027: kısık ses onarımı bu tarihe kadar çalışır, sonra kendiliğinden devreden çıkar
medya_kilidi = threading.Lock()
medya_no = [0]


def _calistir(komut, sure=4):
    try:
        return subprocess.run(komut, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=sure).stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def oynaticilari_duraklat():
    """Tarayıcı (YouTube vb.), VLC ve benzeri oynatıcılara ‘duraklat’ der. Kapatmaz; öğretmen dönünce kaldığı yerden sürdürür."""
    adlar = []
    if shutil.which("dbus-send"):
        cikti = _calistir(["dbus-send", "--session", "--dest=org.freedesktop.DBus", "--type=method_call", "--print-reply",
                           "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames"])
        adlar = re.findall(r'"(org\.mpris\.MediaPlayer2\.[^"]+)"', cikti)
        for ad in adlar:
            _calistir(["dbus-send", "--session", "--dest=" + ad, "--type=method_call", "--print-reply", "--reply-timeout=2000",
                       "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player.Pause"], 3)
    elif shutil.which("gdbus"):
        cikti = _calistir(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path", "/org/freedesktop/DBus",
                           "--method", "org.freedesktop.DBus.ListNames"])
        adlar = re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", cikti)
        for ad in adlar:
            _calistir(["gdbus", "call", "--session", "--timeout", "2", "--dest", ad, "--object-path", "/org/mpris/MediaPlayer2",
                       "--method", "org.mpris.MediaPlayer2.Player.Pause"], 3)
    elif shutil.which("playerctl"):
        _calistir(["playerctl", "-a", "pause"], 3)
    return adlar


# ---------- sesli duyuru (anons) ----------
ANONS = {"no": 0, "iptal": 0, "surec": None, "eski": None, "duran": [], "suren": ""}
# eski: anonstan önceki (sessiz mi, ses düzeyi) · duran: anons için duraklatılan oynatıcılar · suren: o an çalan (anons|uyari)


def _c(komut, sure=4):
    """Çıktısı okunacak komutlar İngilizce çalıştırılır (pactl çıktısı dile göre değişir)."""
    try:
        return subprocess.run(komut, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=sure,
                              env=dict(os.environ, LC_ALL="C", LANG="C")).stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def calan_oynaticilar():
    """O an gerçekten çalan oynatıcılar (anons bitince yalnızca bunlar sürdürülür)."""
    if not shutil.which("dbus-send"):
        return []
    cikti = _calistir(["dbus-send", "--session", "--dest=org.freedesktop.DBus", "--type=method_call", "--print-reply",
                       "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames"])
    calan = []
    for ad in re.findall(r'"(org\.mpris\.MediaPlayer2\.[^"]+)"', cikti):
        d = _calistir(["dbus-send", "--session", "--dest=" + ad, "--type=method_call", "--print-reply", "--reply-timeout=1500",
                       "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.Get",
                       "string:org.mpris.MediaPlayer2.Player", "string:PlaybackStatus"], 3)
        if '"Playing"' in d:
            calan.append(ad)
    return calan


def oynaticiya(ad, komut):
    _calistir(["dbus-send", "--session", "--dest=" + ad, "--type=method_call", "--print-reply", "--reply-timeout=2000",
               "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player." + komut], 3)


def zil_dosyasi():
    """Anonstan önce çalan iki notalı uyarı sesi; ilk kullanımda üretilir."""
    yol = os.path.join(ONBELLEK, "anons-zili.wav")
    if not os.path.exists(yol):
        import wave, struct
        os.makedirs(ONBELLEK, exist_ok=True)
        hiz, veri = 22050, []
        for frekans, sure in ((659.25, 0.55), (523.25, 0.85)):
            n = int(hiz * sure)
            for i in range(n):
                zarf = min(1.0, i / (hiz * 0.01)) * math.exp(-3.2 * i / n)
                veri.append(int(15000 * zarf * (math.sin(2 * math.pi * frekans * i / hiz) + 0.3 * math.sin(4 * math.pi * frekans * i / hiz))))
        with wave.open(yol + ".yeni", "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(hiz)
            w.writeframes(struct.pack("<%dh" % len(veri), *[max(-32767, min(32767, v)) for v in veri]))
        os.replace(yol + ".yeni", yol)
    return yol


def _oynat(dosya, benim):
    for komut in (["paplay", dosya], ["aplay", "-q", dosya], ["mpv", "--no-video", "--really-quiet", dosya]):
        if not shutil.which(komut[0]):
            continue
        try:
            p = subprocess.Popen(komut, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            continue
        ANONS["surec"] = p
        try:
            p.wait(timeout=90)
        except Exception:
            p.kill()
        ANONS["surec"] = None
        return True
    return False


def anons_cal(yol, yinele, kilitli_mi, uyari=False):
    """Sesli duyuru: çalan video/ses duraklatılır, tahtanın sesi kısıksa geçici olarak açılır, uyarı zili ve anons çalınır,
    sonra ses ayarı eski hâline döner ve (tahta açıksa) duraklatılanlar sürdürülür.
    uyari=True: öğretmenin kısa sesli uyarısı; zil çalınmaz, bir kez okunur, ses yalnızca çok kısıksa açılır."""
    if uyari and ANONS["suren"] == "anons":
        return                                   # idarenin duyurusu bölünmez
    ANONS["no"] += 1
    ANONS["suren"] = "uyari" if uyari else "anons"
    alt, hedef = (40, "55%") if uyari else (70, "80%")
    benim = ANONS["no"]

    def gecerli():
        return benim == ANONS["no"] and ANONS["iptal"] < benim       # yenisi gelmedi, duyuru kaldırılmadı

    def is_():
        calan, pactl = [], bool(shutil.which("pactl"))
        try:
            calan = calan_oynaticilar()
            for ad in calan:
                oynaticiya(ad, "Pause")
                if ad not in ANONS["duran"]:
                    ANONS["duran"].append(ad)
            if pactl:
                if ANONS["eski"] is None:        # art arda anonslarda ilk andaki ayar saklanır, en sonda ona dönülür
                    m = re.search(r"(\d+)%", _c(["pactl", "get-sink-volume", "@DEFAULT_SINK@"]))
                    ANONS["eski"] = ("yes" in _c(["pactl", "get-sink-mute", "@DEFAULT_SINK@"]).lower(), int(m.group(1)) if m else None)
                sessiz, duzey = ANONS["eski"]
                if sessiz:
                    _calistir(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], 3)
                if duzey is not None and duzey < alt:
                    _calistir(["pactl", "set-sink-volume", "@DEFAULT_SINK@", hedef], 3)
            sira = [yol] if uyari else [zil_dosyasi()] + [yol] * max(1, min(int(yinele), 3))
            for k, dosya in enumerate(sira):
                if not gecerli():
                    break
                if k >= 2:
                    time.sleep(0.9)              # yineleme öncesi kısa ara
                    if not gecerli():
                        break
                _oynat(dosya, benim)
        except Exception as h:
            print("anons çalınamadı:", h, flush=True)
        finally:
            if benim == ANONS["no"]:             # yeni bir anons başlamadıysa ses ayarı eski hâline döner
                eski, ANONS["eski"] = ANONS["eski"], None
                duran, ANONS["duran"], ANONS["suren"] = ANONS["duran"], [], ""
                if pactl and eski:
                    if eski[1] is not None and eski[1] < 70:     # değişmediyse aynı düzeyi yeniden yazmak zararsızdır
                        _calistir(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "%d%%" % eski[1]], 3)
                    if eski[0]:
                        _calistir(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], 3)
                if not kilitli_mi():
                    for ad in duran:
                        oynaticiya(ad, "Play")
    threading.Thread(target=is_, daemon=True).start()


def anons_durdur():
    ANONS["iptal"] = ANONS["no"]
    p = ANONS["surec"]
    if p is not None:
        try:
            p.terminate()
        except Exception:
            pass


def kisik_sesleri_ac():
    """0.8.1 ve 0.9.0 sürümleri, kilitlenince duraklamayan programların sesini kısıyordu; tahta o hâlde kapatılınca
    Pardus ‘bu program sessiz’ ayarını kalıcı hatırlıyor ve örneğin Chrome’dan hiç ses çıkmıyordu.
    Bu sürüm hiçbir programın sesini kısmaz; önceki sürümlerin kıstığı sesleri de buradan geri açar."""
    if time.time() > ONARIM_BITIS or not shutil.which("pactl"):
        return 0
    try:
        cikti = subprocess.run(["pactl", "list", "sink-inputs"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=4,
                               env=dict(os.environ, LC_ALL="C", LANG="C")).stdout.decode("utf-8", "replace")
    except Exception:
        return 0
    acilan = 0
    for blok in re.split(r"(?m)^Sink Input #", cikti)[1:]:
        no = re.match(r"\d+", blok)
        if no and re.search(r"(?m)^\s*Mute:\s*yes\s*$", blok):
            _calistir(["pactl", "set-sink-input-mute", no.group(0), "0"], 3)
            acilan += 1
    return acilan


def sesleri_geri_ac():
    try:
        with open(SUSTURULAN) as f:
            liste = json.load(f)
        os.remove(SUSTURULAN)
    except Exception:
        return
    for no in liste if isinstance(liste, list) else []:
        _calistir(["pactl", "set-sink-input-mute", str(int(no)), "0"], 3)


def medya_duraklat(yayin_var):
    medya_no[0] += 1

    def is_():
        try:
            oynaticilari_duraklat()          # yalnızca ‘duraklat’ denir; hiçbir programın sesi kısılmaz
        except Exception as h:
            print("medya duraklatılamadı:", h, flush=True)
    threading.Thread(target=is_, daemon=True).start()


def medya_serbest():
    medya_no[0] += 1

    def is_():
        with medya_kilidi:
            sesleri_geri_ac()
    threading.Thread(target=is_, daemon=True).start()


class Ekran:
    def __init__(self):
        self.durum = {"k": True, "qr": "", "ad": "", "bekle": 0, "hata": "Servis bekleniyor…", "ag": False, "bekleniyor": True}
        self.sok = None
        self.tampon = b""
        self.girilen = ""
        self.matris = None
        self.qr_metin = None
        self.resim = None          # kilit ekranı görseli (pixbuf)
        self.resim_s = None
        self.tus_acik = False      # görselli kipte tuş takımı açık mı
        self.yapilan = set()
        self.yayin_id = None
        self.oynatici = None
        self.izlenebilir = False
        self.yayin_basladi = 0
        self.goster_pencere = None   # öğretmenin telefondan gönderdiği görselin tam ekran penceresi
        self.goster_alan = None
        self.goster_pb = None
        self.sayac_pencere = None    # geri sayım penceresi
        self.sayac_etiket = None
        self.sayac_bicim = None      # (id, tam ekran mı)
        self.sayac_kutu = None       # köşe görünümündeki yuvarlak kutu
        self.sayac_caldi = None      # süre bitti sesi hangi sayaç için çalındı
        self.kareler = []            # kilit ekranında dönen görseller: [{"yol", "s"}]
        self.kare_no = 0
        self.kare_zaman = 0
        self.duyuru_pencere = None   # tahta açıkken duyuru penceresi
        self.duyuru_no = None
        self.duyuru_ses_zaman = 0
        self.sistem_pencere = None   # sistem güncellemesi sürerken açık tahtadaki küçük uyarı
        os.makedirs(ONBELLEK, exist_ok=True)
        try:
            with open(os.path.join(ONBELLEK, "duvar")) as f:
                self.duvar_s = f.read().strip()
        except Exception:
            self.duvar_s = ""

        ekran = Gdk.Screen.get_default()
        saglayici = Gtk.CssProvider()
        saglayici.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(ekran, saglayici, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        try:
            g = Gdk.Display.get_default().get_primary_monitor().get_geometry()
            self.gen, self.yuk = g.width, g.height
        except Exception:
            self.gen, self.yuk = 1920, 1080
        b = self.b = self.yuk / 1080.0   # ölçek

        w = self.pencere = Gtk.Window(title="ACB Tahta")
        w.set_name("kok")
        w.set_decorated(False)
        w.set_deletable(False)
        w.set_keep_above(True)
        w.stick()
        w.set_skip_taskbar_hint(True)
        w.set_skip_pager_hint(True)
        w.set_default_size(self.gen, self.yuk)
        w.connect("delete-event", lambda *a: True)
        w.connect("key-press-event", self.tus)

        def etiket(ad, punto, metin=""):
            e = Gtk.Label(label=metin)
            e.set_name(ad)
            e.override_font(font(punto * b))
            e.set_line_wrap(True)
            e.set_justify(Gtk.Justification.CENTER)
            return e

        katman = Gtk.Overlay()
        self.arka = Gtk.DrawingArea()
        self.arka.connect("draw", self.arka_ciz)
        katman.add(self.arka)

        # Üst şerit: okul adı, tahta adı, saat ve tarih. Görsel yüklense de HER ZAMAN görünür.
        ust = self.ust = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=int(30 * b))
        ust.set_name("ust")
        ust.set_valign(Gtk.Align.START)
        ust.set_halign(Gtk.Align.FILL)
        ust_sol = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.e_okul = etiket("okul", 30)
        self.e_baslik = etiket("tahta", 20)
        for e in (self.e_okul, self.e_baslik):
            e.set_justify(Gtk.Justification.LEFT)
            e.set_halign(Gtk.Align.START)
            ust_sol.pack_start(e, False, False, 0)
        ust_sag = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.e_saat = etiket("saat", 40)
        self.e_tarih = etiket("tarih", 16)
        for e in (self.e_saat, self.e_tarih):
            e.set_justify(Gtk.Justification.RIGHT)
            e.set_halign(Gtk.Align.END)
            ust_sag.pack_start(e, False, False, 0)
        ust.pack_start(ust_sol, True, True, 0)
        ust.pack_end(ust_sag, False, False, 0)
        self.e_ders = etiket("ders", 26)         # "Dersin başlamasına 4 dk"
        ust.set_center_widget(self.e_ders)
        katman.add_overlay(ust)

        kutu = self.kutu = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=int(60 * b))
        kutu.set_name("kart")

        sol = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(14 * b))
        self.alan = Gtk.DrawingArea()
        self.alan.set_halign(Gtk.Align.CENTER)
        self.alan.connect("draw", self.ciz)
        sol.pack_start(self.alan, False, False, 0)
        self.e_okut = etiket("aciklama", 20, "Telefonunuzun kamerasıyla okutun")
        sol.pack_start(self.e_okut, False, False, 0)
        self.e_ag = etiket("ag", 13)
        sol.pack_start(self.e_ag, False, False, 0)
        self.d_kod = Gtk.Button(label="Kodla aç")
        self.d_kod.get_style_context().add_class("tus")
        self.d_kod.get_child().override_font(font(16 * b))
        self.d_kod.set_can_focus(False)
        self.d_kod.connect("clicked", self.tus_takimi_ac_kapa)
        self.d_kod.set_no_show_all(True)
        sol.pack_start(self.d_kod, False, False, 0)

        sag = self.sag = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(12 * b))
        self.e_girilen = etiket("girilen", 38, "______")
        self.e_hata = etiket("hata", 18)

        # Tahtayı açmanın üç adımı: büyük numara + kısa cümle
        self.adimlar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(18 * b))
        for no, metin in enumerate(("Telefonunuzun kamerasını açın", "Kamerayı karekoda tutun", "Çıkan yazıya dokunun"), 1):
            satir = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=int(18 * b))
            numara = etiket("numara", 28, str(no))
            numara.set_valign(Gtk.Align.CENTER)
            yazi = etiket("adim", 26, metin)
            yazi.set_justify(Gtk.Justification.LEFT)
            yazi.set_halign(Gtk.Align.START)
            satir.pack_start(numara, False, False, 0)
            satir.pack_start(yazi, False, False, 0)
            self.adimlar.pack_start(satir, False, False, 0)
        sag.pack_start(self.adimlar, False, False, 0)

        # Tuş takımı yalnızca "Kodla aç"a basılınca görünür
        self.tus_kutusu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(12 * b))
        self.tus_kutusu.pack_start(etiket("aciklama", 15, "Telefondaki 6 haneli kodu girin"), False, False, 0)
        self.tus_kutusu.pack_start(self.e_girilen, False, False, 0)
        izgara = Gtk.Grid(row_spacing=int(10 * b), column_spacing=int(10 * b))
        izgara.set_halign(Gtk.Align.CENTER)
        for i, t in enumerate(["1", "2", "3", "4", "5", "6", "7", "8", "9", "Sil", "0", "Tamam"]):
            d = Gtk.Button(label=t)
            d.get_style_context().add_class("tus")
            d.set_size_request(int(116 * b), int(80 * b))
            d.get_child().override_font(font(24 * b))
            d.set_can_focus(False)
            d.connect("clicked", self.tus_basildi, t)
            izgara.attach(d, i % 3, i // 3, 1, 1)
        self.tus_kutusu.pack_start(izgara, False, False, 0)
        sag.pack_start(self.tus_kutusu, False, False, 0)
        sag.pack_start(self.e_hata, False, False, 0)
        sag.set_no_show_all(True)

        kutu.pack_start(sol, False, False, 0)
        kutu.pack_start(sag, False, False, 0)
        katman.add_overlay(kutu)

        # Duyuru / acil durum: kilit ekranının üstünü tamamen kaplar (tahta açıkken ayrı pencerede gösterilir).
        self.duyuru_kutu = Gtk.EventBox()
        self.duyuru_kutu.set_name("duyuru")
        dk = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(30 * b))
        dk.set_valign(Gtk.Align.CENTER)
        self.e_duyuru_baslik = etiket("duyurubaslik", 34, "DUYURU")
        self.e_duyuru = etiket("duyuruyazi", 64)
        self.e_duyuru.set_max_width_chars(30)
        for e in (self.e_duyuru_baslik, self.e_duyuru):
            dk.pack_start(e, False, False, 0)
        for kenarlik in (dk.set_margin_start, dk.set_margin_end):
            kenarlik(int(80 * b))
        self.duyuru_kutu.add(dk)
        dk.show_all()                            # içerik hazır; kutunun kendisi duyuru gelene kadar gizli
        self.duyuru_kutu.set_no_show_all(True)
        katman.add_overlay(self.duyuru_kutu)
        w.add(katman)
        katman.show_all()
        for c in sag.get_children():
            c.show_all()

        self.uygula()
        GLib.timeout_add(1000, self.saniye)
        self.baglan()

    # ---------- servis bağlantısı ----------
    def baglan(self):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(SOKET)
            s.setblocking(False)
            self.sok = s
            self.tampon = b""
            GLib.io_add_watch(s.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.oku)
            self.gonder({"masaustu": masaustu()})    # klasör dağıtımı için: servis masaüstünün yerini bilsin
        except Exception:
            self.sok = None

    def koptu(self):
        try:
            self.sok.close()
        except Exception:
            pass
        self.sok = None
        # servis yoksa kilitli kal, yayını bırak
        self.durum = dict(self.durum, k=True, yayin=None, isler=[], hata="Servis bekleniyor…", bekleniyor=True)
        self.uygula()

    def oku(self, fd, kosul):
        try:
            veri = self.sok.recv(65536)
        except BlockingIOError:
            return True
        except Exception:
            veri = b""
        if not veri:
            self.koptu()
            return False
        self.tampon += veri
        *satirlar, self.tampon = self.tampon.split(b"\n")
        for satir in satirlar[-1:]:
            try:
                self.durum = json.loads(satir.decode())
            except Exception:
                continue
            try:
                self.uygula()
            except Exception as h:
                print("uygula hatası:", h, flush=True)
        return True

    def gonder(self, veri):
        if self.sok:
            try:
                self.sok.sendall((json.dumps(veri) + "\n").encode())
            except Exception:
                self.koptu()

    # ---------- görünüm ----------
    def uygula(self):
        d = self.durum
        if d.get("v") and d["v"] != SURUM and diskteki_surum() != SURUM:
            # Program uzaktan güncellendi: yeni kilit ekranı yüklensin diye çık (başlatıcı 1 sn'de yeniden açar)
            self.oynatici_durdur()
            Gtk.main_quit()
            return
        # tahta kilitlendiği an oynayan video ve ses duraklatılır
        # (program açılırken ya da servis koptuğunda görünen geçici kilitte değil: güncellemede öğretmenin videosu durmasın)
        if not d.get("bekleniyor"):
            k = bool(d.get("k", True))
            if k != getattr(self, "onceki_k", None):
                self.onceki_k = k
                if k:
                    medya_duraklat(lambda: bool(self.durum.get("yayin")))
                else:
                    medya_serbest()
        self.e_okul.set_text(d.get("okul") or "ACB Tahta")
        self.e_baslik.set_text(d.get("ad") or "")
        if d.get("bekle"):
            self.e_hata.set_text(f"{d.get('hata', '')} — {d['bekle']} sn bekleyin")
        else:
            self.e_hata.set_text(d.get("hata", ""))
        self.e_ag.set_text("" if d.get("ag") else "İnternet yok — kodla açılabilir")

        metin = d.get("qr") or ""
        if metin != self.qr_metin:
            self.qr_metin = metin
            self.matris = None
            if qrcode and metin:
                try:
                    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
                    q.add_data(metin)
                    q.make(fit=True)
                    self.matris = q.get_matrix()
                except Exception:
                    self.matris = None
            self.alan.queue_draw()

        # kilit ekranı görseli: tahtaya özel görsel (varsa) + teneffüs panosundaki görseller sırayla döner
        g = d.get("gorsel")
        kareler = ([g] if g else []) + list((d.get("pano") or {}).get("liste") or [])
        gs = "|".join(k["s"] for k in kareler) or None
        if gs != self.resim_s:
            self.resim_s = gs
            self.kareler = kareler
            self.kare_no = 0
            self.kare_yukle()
            self.tus_acik = False
        self.yerlesim()

        # duvar kâğıdı
        dv = d.get("duvar")
        ds = dv["s"] if dv else ""
        if "duvar" in d and ds != self.duvar_s:
            duvar_ayarla(dv["yol"] if dv else None)
            self.duvar_s = ds
            try:
                with open(os.path.join(ONBELLEK, "duvar"), "w") as f:
                    f.write(ds)
            except Exception:
                pass

        # masaüstüne konacak dosyalar
        for is_ in d.get("isler") or []:
            if is_.get("id") in self.yapilan:
                continue
            self.yapilan.add(is_.get("id"))
            if is_.get("tur") == "dosya":
                try:
                    hedef = os.path.join(masaustu(), "ACB Gelenler")
                    os.makedirs(hedef, exist_ok=True)
                    kopya = os.path.join(hedef, os.path.basename(is_.get("ad") or "dosya"))
                    shutil.copy(is_["yol"], kopya)
                    if is_.get("ac"):            # öğretmen telefonundan gönderdi: hemen göster
                        if kopya.lower().endswith(RESIM_UZANTI):
                            self.resim_goster(kopya)
                        else:
                            subprocess.Popen(["xdg-open", kopya], start_new_session=True,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception as h:
                    print("dosya kopyalanamadı:", h, flush=True)
            elif is_.get("tur") == "baglanti":
                try:
                    if re.match(r"https?://", str(is_.get("url", ""))):
                        subprocess.Popen(["xdg-open", is_["url"]], start_new_session=True,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception as h:
                    print("bağlantı açılamadı:", h, flush=True)
            self.gonder({"bitti": is_.get("id")})

        # video yayını
        y = d.get("yayin")
        yid = y["id"] if y else None
        if yid != self.yayin_id:
            self.oynatici_durdur()
            self.yayin_id = yid
            if y:
                self.oynatici_baslat(dict(y, p=d.get("p", "")))

        self.sayac_guncelle()
        self.uyari_guncelle()
        self.duyuru_guncelle()
        self.sistem_guncelle_goster()
        self.e_ders.set_text(self.ust_serit_yazisi())
        if d.get("k", True):
            self.resim_kapat()               # tahta kilitlenince gönderilen görsel ekranda kalmaz
        if d.get("k", True) and not y:
            self.kilitle_goster()
        else:
            self.girilen = ""
            self.yaz()
            if self.tus_acik:
                self.tus_acik = False      # bir sonraki kilitte yine üç adım görünsün
                self.yerlesim()
            self.klavye_birak()
            self.pencere.hide()

    # ---------- kilit ekranında dönen görseller ----------
    def kare_yukle(self):
        self.kare_zaman = time.time()
        self.resim = None
        if self.kareler:
            try:
                self.resim = GdkPixbuf.Pixbuf.new_from_file(self.kareler[self.kare_no % len(self.kareler)]["yol"])
            except Exception:
                self.resim = None
        self.arka.queue_draw()

    def kare_ilerlet(self):
        """Birden fazla görsel varsa, süresi dolunca sıradakine geçer (yalnızca kilit ekranı görünürken)."""
        if len(self.kareler) < 2 or not self.durum.get("k", True):
            return
        sn = max(5, int((self.durum.get("pano") or {}).get("sn", 10) or 10))
        if time.time() - self.kare_zaman >= sn:
            self.kare_no = (self.kare_no + 1) % len(self.kareler)
            self.kare_yukle()

    @staticmethod
    def ders_yazisi(ders, simdi=None):
        if not ders:
            return ""
        kalan = ders.get("an", 0) - (simdi if simdi is not None else time.time())
        if kalan <= 0:
            return ""
        dk = int(math.ceil(kalan / 60.0))
        return ("Dersin bitmesine %d dk" if ders.get("t") == "biter" else "Dersin başlamasına %d dk") % dk

    # ---------- sistem güncellemesi uyarısı ----------
    def sistem_guncelle_goster(self):
        """Pardus güncellemesi kurulurken tahta kapatılmamalı: kilitliyken üst şeritte, açıkken sol üstte küçük bir uyarı durur."""
        suruyor = bool(self.durum.get("sistem"))
        if suruyor and not self.durum.get("k", True):
            if self.sistem_pencere is None:
                b = self.b
                w = Gtk.Window(title="ACB Tahta - Sistem güncellemesi")
                w.set_decorated(False)
                w.set_keep_above(True)
                w.set_skip_taskbar_hint(True)
                w.set_accept_focus(False)
                w.set_name("sayac")
                try:
                    ekran = w.get_screen()
                    gorsel = ekran.get_rgba_visual()
                    if gorsel is not None and ekran.is_composited():
                        w.set_visual(gorsel)
                        w.set_app_paintable(True)
                        w.set_name("sayackose")
                except Exception:
                    pass
                kutu = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
                kutu.set_name("sayackutu")
                yazi = Gtk.Label(label="Sistem güncelleniyor · tahtayı kapatmayın")
                yazi.set_name("sayacyazi")
                yazi.modify_font(font(15 * b))
                kutu.pack_start(yazi, True, True, int(6 * b))
                w.add(kutu)
                w.connect("delete-event", lambda *a: True)
                w.show_all()
                w.resize(1, 1)
                w.move(int(22 * b), int(22 * b))
                self.sistem_pencere = w
        elif self.sistem_pencere is not None:
            self.sistem_pencere.destroy()
            self.sistem_pencere = None
        return suruyor

    def ust_serit_yazisi(self):
        if self.durum.get("sistem"):
            return "Sistem güncelleniyor — tahtayı kapatmayın"
        return self.ders_yazisi(self.durum.get("ders"))

    # ---------- duyuru ve acil durum ----------
    def ses(self, ad):
        for komut in (["canberra-gtk-play", "-i", ad], ["paplay", "/usr/share/sounds/freedesktop/stereo/%s.oga" % ad]):
            try:
                subprocess.Popen(komut, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                continue

    def uyari_guncelle(self):
        """Öğretmenin telefonundan seçtiği kısa sesli uyarı: ekranda bir şey açılmaz, ders bölünmez."""
        u = self.durum.get("uyari") or {}
        if not u.get("id") or u["id"] == getattr(self, "uyari_no", None):
            return
        self.uyari_no = u["id"]
        if time.time() < u.get("bitis", 0) and not self.durum.get("k", True) and os.path.exists(str(u.get("yol", ""))):
            anons_cal(str(u["yol"]), 1, lambda: bool(self.durum.get("k", True)), uyari=True)

    def duyuru_guncelle(self):
        dy = self.durum.get("duyuru")
        kilit_gorunur = self.durum.get("k", True) and not self.durum.get("yayin")
        if not dy:
            self.duyuru_kutu.hide()
            if self.duyuru_pencere is not None:
                self.duyuru_pencere.destroy()
                self.duyuru_pencere = None
            if self.duyuru_no is not None:
                anons_durdur()
            self.duyuru_no = None
            return
        acil = bool(dy.get("acil"))
        if acil and time.time() - self.duyuru_ses_zaman >= 4:      # acil durumda uyarı sesi 4 saniyede bir yinelenir
            self.duyuru_ses_zaman = time.time()
            self.ses("alarm-clock-elapsed")
        elif not acil and self.duyuru_no != dy.get("id"):
            if dy.get("ses") and os.path.exists(str(dy["ses"])):
                anons_cal(str(dy["ses"]), dy.get("yinele", 2), lambda: bool(self.durum.get("k", True)))
            else:
                self.ses("message")
        if kilit_gorunur:
            if self.duyuru_pencere is not None:
                self.duyuru_pencere.destroy()
                self.duyuru_pencere = None
            self.duyuru_kutu.set_name("duyuruacil" if acil else "duyuru")
            self.e_duyuru_baslik.set_text("ACİL DURUM" if acil else "DUYURU")
            self.e_duyuru.set_text(dy.get("metin", ""))
            self.duyuru_kutu.show()
        else:
            self.duyuru_kutu.hide()
            if self.duyuru_pencere is None or self.duyuru_no != dy.get("id"):
                if self.duyuru_pencere is not None:
                    self.duyuru_pencere.destroy()
                b = self.b
                w = Gtk.Window(title="ACB Tahta - Duyuru")
                w.set_name("duyuruacil" if acil else "duyuru")
                w.set_decorated(False)
                w.set_keep_above(True)
                w.set_skip_taskbar_hint(True)
                kutu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(30 * b))
                kutu.set_valign(Gtk.Align.CENTER)
                baslik = Gtk.Label(label="ACİL DURUM" if acil else "DUYURU")
                baslik.set_name("duyurubaslik")
                baslik.modify_font(font(34 * b))
                yazi = Gtk.Label(label=dy.get("metin", ""))
                yazi.set_name("duyuruyazi")
                yazi.modify_font(font(64 * b))
                yazi.set_line_wrap(True)
                yazi.set_max_width_chars(30)
                yazi.set_justify(Gtk.Justification.CENTER)
                tamam = Gtk.Button(label="Tamam, gördüm")
                tamam.get_style_context().add_class("kapat")
                tamam.modify_font(font(24 * b))
                tamam.set_halign(Gtk.Align.CENTER)
                kimlik = dy.get("id")
                tamam.connect("clicked", lambda *a: self.gonder({"duyuru_kapat": kimlik}))
                for e in (baslik, yazi, tamam):
                    kutu.pack_start(e, False, False, 0)
                for kenarlik in (kutu.set_margin_start, kutu.set_margin_end):
                    kenarlik(int(80 * b))
                w.add(kutu)
                w.connect("delete-event", lambda *a: True)
                w.show_all()
                w.fullscreen()
                self.duyuru_pencere = w
            self.duyuru_pencere.present()
        self.duyuru_no = dy.get("id")

    # ---------- telefondan gönderilen görsel ----------
    def resim_goster(self, yol):
        try:
            self.goster_pb = GdkPixbuf.Pixbuf.new_from_file(yol)
        except Exception as h:
            print("görsel açılamadı:", h, flush=True)
            subprocess.Popen(["xdg-open", yol], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        if self.goster_pencere is None:
            w = Gtk.Window(title="ACB Tahta - Görsel")
            w.set_name("goster")
            w.set_decorated(False)
            katman = Gtk.Overlay()
            alan = Gtk.DrawingArea()
            alan.connect("draw", self.goster_ciz)
            katman.add(alan)
            kapat = Gtk.Button(label="✕  Kapat")
            kapat.get_style_context().add_class("kapat")
            kapat.modify_font(font(20 * self.b))
            kapat.set_halign(Gtk.Align.END)
            kapat.set_valign(Gtk.Align.START)
            kapat.set_margin_top(int(20 * self.b))
            kapat.set_margin_end(int(20 * self.b))
            kapat.connect("clicked", lambda *a: self.resim_kapat())
            katman.add_overlay(kapat)
            w.add(katman)
            w.connect("delete-event", lambda *a: (self.resim_kapat(), True)[1])
            self.goster_pencere, self.goster_alan = w, alan
        self.goster_pencere.show_all()
        self.goster_pencere.fullscreen()
        self.goster_pencere.present()
        self.goster_alan.queue_draw()

    def goster_ciz(self, alan, cr):
        gen, yuk = alan.get_allocated_width(), alan.get_allocated_height()
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        p = self.goster_pb
        if p is None:
            return False
        oran = min(gen / float(p.get_width()), yuk / float(p.get_height()))
        cr.save()
        cr.translate((gen - p.get_width() * oran) / 2.0, (yuk - p.get_height() * oran) / 2.0)
        cr.scale(oran, oran)
        Gdk.cairo_set_source_pixbuf(cr, p, 0, 0)
        cr.paint()
        cr.restore()
        return False

    def resim_kapat(self):
        if self.goster_pencere is not None:
            self.goster_pencere.hide()
        self.goster_pb = None

    # ---------- geri sayım ----------
    @staticmethod
    def sayac_yazisi(kalan):
        kalan = max(0, int(kalan))
        if kalan >= 3600:
            return "%d:%02d:%02d" % (kalan // 3600, kalan % 3600 // 60, kalan % 60)
        return "%d:%02d" % (kalan // 60, kalan % 60)

    def sayac_kalan(self):
        s = self.durum.get("sayac")
        return None if not s else int(math.ceil(s["bitis"] - time.time()))

    def sayac_pencere_kur(self, s):
        if self.sayac_pencere is not None:
            self.sayac_pencere.destroy()
        tam = bool(s.get("tam", True))
        b = self.b
        w = Gtk.Window(title="ACB Tahta - Geri sayım")
        w.set_decorated(False)
        w.set_keep_above(True)
        w.set_skip_taskbar_hint(True)
        etiket = Gtk.Label(label="")
        etiket.set_name("sayacyazi")
        kapat = Gtk.Button(label="✕  Kapat" if tam else "✕")
        kapat.connect("clicked", lambda *a: self.gonder({"sayac_kapat": s.get("id")}))
        self.sayac_kutu = None
        if tam:
            w.set_name("sayac")
            etiket.modify_font(font(260 * b))
            kapat.get_style_context().add_class("kapat")
            kapat.modify_font(font(20 * b))
            kapat.set_halign(Gtk.Align.END)
            kutu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(10 * b))
            for kenarlik in (kutu.set_margin_top, kutu.set_margin_bottom, kutu.set_margin_start, kutu.set_margin_end):
                kenarlik(int(20 * b))
            kutu.pack_start(kapat, False, False, 0)
            kutu.pack_start(etiket, True, True, 0)
        else:
            # Köşe görünümü: küçük, kenarları yuvarlak, yarı saydam bir hap; dersin üstünü olabildiğince az kapatır.
            w.set_name("sayac")                      # saydamlık desteklenmiyorsa düz koyu zemin
            w.set_accept_focus(False)
            try:
                ekran = w.get_screen()
                gorsel = ekran.get_rgba_visual()
                if gorsel is not None and ekran.is_composited():
                    w.set_visual(gorsel)
                    w.set_app_paintable(True)
                    w.set_name("sayackose")              # saydam pencere: yalnızca yuvarlak kutu görünür
            except Exception:
                pass
            etiket.modify_font(font(40 * b))
            kapat.get_style_context().add_class("carpi")
            kapat.modify_font(font(15 * b))
            kapat.set_valign(Gtk.Align.CENTER)
            kutu = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=int(8 * b))
            kutu.set_name("sayackutu")
            kutu.pack_start(etiket, True, True, 0)
            kutu.pack_start(kapat, False, False, 0)
            self.sayac_kutu = kutu
            w.set_gravity(Gdk.Gravity.NORTH_EAST)      # konum sağ üst köşeye göre verilir; yazı uzasa da köşede kalır
        w.add(kutu)
        w.connect("delete-event", lambda *a: True)
        w.show_all()
        if tam:
            w.fullscreen()
        else:
            w.resize(1, 1)
            w.move(self.gen - int(22 * b), int(22 * b))
        self.sayac_pencere, self.sayac_etiket, self.sayac_bicim = w, etiket, (s.get("id"), tam)

    def sayac_ses(self):
        for komut in (["canberra-gtk-play", "-i", "complete"],
                      ["paplay", "/usr/share/sounds/freedesktop/stereo/complete.oga"]):
            try:
                subprocess.Popen(komut, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                continue

    def sayac_guncelle(self):
        """Geri sayım: tahta açıkken ayrı pencerede (tam ekran ya da köşede), kilitliyken üst şeritte gösterilir."""
        s = self.durum.get("sayac")
        kalan = self.sayac_kalan()
        if not s or self.durum.get("k", True):
            if self.sayac_pencere is not None:
                self.sayac_pencere.destroy()
                self.sayac_pencere = self.sayac_etiket = self.sayac_bicim = None
            return
        if self.sayac_bicim != (s.get("id"), bool(s.get("tam", True))):
            self.sayac_pencere_kur(s)
        bitti = kalan <= 0
        if self.sayac_kutu is not None:              # köşe görünümü: son 10 saniyede sarı, bitince kırmızı
            stil = self.sayac_kutu.get_style_context()
            for sinif, kosul in (("bitti", bitti), ("son", (not bitti) and kalan <= 10)):
                (stil.add_class if kosul else stil.remove_class)(sinif)
        else:
            self.sayac_pencere.set_name("sayacbitti" if bitti else "sayac")
        if bitti:
            self.sayac_etiket.modify_font(font((150 if s.get("tam", True) else 26) * self.b))
            self.sayac_etiket.set_text("SÜRE BİTTİ")
            if self.sayac_caldi != s.get("id"):
                self.sayac_caldi = s.get("id")
                self.sayac_ses()
                GLib.timeout_add(1500, lambda: (self.sayac_ses(), False)[1])
        else:
            self.sayac_etiket.set_text(self.sayac_yazisi(kalan))

    def yerlesim(self):
        """Görsel varsa karekod köşeye küçülür; yoksa ortada büyük durur."""
        b = self.b
        gorselli = self.resim is not None
        boy = int((230 if gorselli else 460) * b)
        self.alan.set_size_request(boy, boy)
        self.e_okut.override_font(font((13 if gorselli else 20) * b))
        if gorselli:
            self.kutu.set_halign(Gtk.Align.END)
            self.kutu.set_valign(Gtk.Align.END)
            kenar = int(28 * b)
        else:
            self.kutu.set_halign(Gtk.Align.CENTER)
            self.kutu.set_valign(Gtk.Align.CENTER)
            kenar = 0
        for ayarla in (self.kutu.set_margin_end, self.kutu.set_margin_bottom):
            ayarla(kenar)
        self.d_kod.set_visible(True)
        self.d_kod.set_label("Tuşları gizle" if self.tus_acik else "İnternet yoksa: kodla aç")
        self.sag.set_visible((not gorselli) or self.tus_acik)
        self.adimlar.set_visible((not gorselli) and not self.tus_acik)
        self.tus_kutusu.set_visible(self.tus_acik)

    def tus_takimi_ac_kapa(self, *a):
        self.tus_acik = not self.tus_acik
        self.yerlesim()

    def kilitle_goster(self):
        w = self.pencere
        w.show()
        w.move(0, 0)
        w.fullscreen()
        w.set_keep_above(True)
        w.present()
        try:
            koltuk = Gdk.Display.get_default().get_default_seat()
            koltuk.grab(w.get_window(), Gdk.SeatCapabilities.KEYBOARD, True, None, None, None)
        except Exception:
            pass

    def klavye_birak(self):
        try:
            Gdk.Display.get_default().get_default_seat().ungrab()
        except Exception:
            pass

    def arka_ciz(self, alan, cr):
        p = self.resim
        if p is None:
            return False
        gen, yuk = alan.get_allocated_width(), alan.get_allocated_height()
        oran = min(gen / float(p.get_width()), yuk / float(p.get_height()))   # kırpmadan sığdır
        cr.save()
        cr.translate((gen - p.get_width() * oran) / 2.0, (yuk - p.get_height() * oran) / 2.0)
        cr.scale(oran, oran)
        Gdk.cairo_set_source_pixbuf(cr, p, 0, 0)
        cr.paint()
        cr.restore()
        return False

    def ciz(self, alan, cr):
        gen, yuk = alan.get_allocated_width(), alan.get_allocated_height()
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(0, 0, gen, yuk)
        cr.fill()
        m = self.matris
        if not m:
            return False
        kare = min(gen, yuk) / float(len(m))
        cr.set_source_rgb(0, 0, 0)
        for y, satir in enumerate(m):
            for x, dolu in enumerate(satir):
                if dolu:
                    cr.rectangle(x * kare, y * kare, kare + 0.5, kare + 0.5)
        cr.fill()
        return False

    # ---------- kod girişi ----------
    def yaz(self):
        self.e_girilen.set_text(self.girilen + "_" * (6 - len(self.girilen)))

    def rakam(self, t):
        if t == "Sil":
            self.girilen = self.girilen[:-1]
        elif t == "Tamam":
            if self.girilen:
                self.gonder({"kod": self.girilen})
                self.girilen = ""
        elif len(self.girilen) < 6:
            self.girilen += t
            if len(self.girilen) == 6:
                self.gonder({"kod": self.girilen})
                self.girilen = ""
        self.yaz()

    def tus_basildi(self, dugme, t):
        self.rakam(t)

    def tus(self, w, olay):
        ad = Gdk.keyval_name(olay.keyval) or ""
        if ad.startswith("KP_"):
            ad = ad[3:]
        if ad in list("0123456789"):
            self.rakam(ad)
        elif ad == "BackSpace":
            self.rakam("Sil")
        elif ad in ("Return", "Enter"):
            self.rakam("Tamam")
        return True   # diğer bütün tuşları yut

    # ---------- video ----------
    def oynatici_baslat(self, y):
        try:
            komut, self.izlenebilir = oynatici_komutu(y)
            self.oynatici = subprocess.Popen(komut, start_new_session=True,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.yayin_basladi = time.time()
        except Exception as h:
            print("oynatıcı başlatılamadı:", h, flush=True)
            self.oynatici = None
            self.gonder({"yayin_bitti": y.get("id")})

    def oynatici_durdur(self):
        p, self.oynatici = self.oynatici, None
        if p is None:
            return
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception:
            pass
        try:
            p.wait(timeout=2)
        except Exception:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except Exception:
                pass

    def saniye(self):
        self.e_saat.set_text(time.strftime("%H:%M"))
        self.onarim_sayac = getattr(self, "onarim_sayac", 0) + 1
        if self.onarim_sayac % 10 == 3:          # önceki sürümlerin kıstığı sesleri geri aç (10 saniyede bir, kısa süren bir denetim)
            threading.Thread(target=kisik_sesleri_ac, daemon=True).start()
        kalan = self.sayac_kalan()
        if kalan is not None and self.durum.get("k", True):
            self.e_tarih.set_text("Kalan süre  " + self.sayac_yazisi(kalan) if kalan > 0 else "SÜRE BİTTİ")
        else:
            self.e_tarih.set_text(tarih_yazisi())
        self.sayac_guncelle()
        self.duyuru_guncelle()
        self.kare_ilerlet()
        self.e_ders.set_text(self.ust_serit_yazisi())
        if self.sok is None:
            self.baglan()
        if self.oynatici is not None and self.izlenebilir and self.oynatici.poll() is not None:
            # video bitti ya da biri kapattı: servise haber ver, kilit geri gelsin
            self.oynatici = None
            self.gonder({"yayin_bitti": self.yayin_id})
        if self.durum.get("k", True) and not self.durum.get("yayin"):
            self.kilitle_goster()   # başka pencere öne geçtiyse geri al
        return True


if __name__ == "__main__":
    ekran_koruyucu_kilidini_kapat()
    Ekran()
    Gtk.main()
