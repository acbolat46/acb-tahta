#!/usr/bin/env python3
# ACB Tahta - tahta kurulumu (kur.sh tarafından root olarak çağrılır)
import os, re, sys, pwd, grp, json, hmac, hashlib, secrets, shutil, subprocess, urllib.request, urllib.error

BURASI = os.path.dirname(os.path.abspath(__file__))
HEDEF = "/opt/acb-tahta"
AYAR_DIZIN = "/etc/acb-tahta"
AYAR = AYAR_DIZIN + "/ayar.json"
KOK = os.environ.get("ACB_KOK", "")          # yalnızca denemeler için
KULLANICI_DOSYA = KOK + HEDEF + "/kullanici"    # kilit ekranının çalışacağı hesap (boşsa hepsi)
SIFRESIZ_ISARET = KOK + HEDEF + "/sifresiz"    # kilit ekranı bunu görünce ekran koruyucu kilidini kapatır


def imza(anahtar, mesaj):
    return hmac.new(anahtar.encode(), mesaj.encode(), hashlib.sha256).hexdigest()


def kisalt(ad):
    cevir = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    s = "".join(c if c.isalnum() else "-" for c in ad.translate(cevir).lower()).strip("-")
    return s or "tahta"


def oturum_kullanicisi():
    """Kurulumu başlatan (masaüstünde oturumu açık) kullanıcı."""
    ad = os.environ.get("SUDO_USER")
    if not ad and os.environ.get("PKEXEC_UID"):
        try:
            ad = pwd.getpwuid(int(os.environ["PKEXEC_UID"])).pw_name
        except Exception:
            ad = None
    if not ad or ad == "root":
        try:
            for satir in subprocess.check_output(["loginctl", "list-sessions", "--no-legend"]).decode().splitlines():
                p = satir.split()
                if len(p) >= 4 and p[3].startswith("seat") and p[2] != "root":
                    ad = p[2]
                    break
        except Exception:
            pass
    return None if ad == "root" else ad


def giris_yoneticisi():
    """Tahtanın oturum açma ekranı: lightdm | gdm | sddm | None"""
    s = ""
    try:
        with open(KOK + "/etc/X11/default-display-manager") as f:
            s = f.read().strip()
    except Exception:
        pass
    if not s:
        s = os.path.realpath(KOK + "/etc/systemd/system/display-manager.service")
    for ad in ("lightdm", "gdm", "sddm"):
        if ad in os.path.basename(s):
            return ad
    for ad, yol in (("lightdm", "/etc/lightdm"), ("gdm", "/etc/gdm3"), ("sddm", "/etc/sddm.conf.d")):
        if os.path.isdir(KOK + yol):
            return ad
    return None


def otomatik_giris(kullanici, ac):
    """Açılışta şifre sorulmasını kapatır (ac=True) ya da eski haline döndürür. Kullanılan yöneticiyi döndürür."""
    yon = giris_yoneticisi()
    if yon == "lightdm":
        yol = KOK + "/etc/lightdm/lightdm.conf.d/zz-acb-tahta.conf"
        if ac:
            os.makedirs(os.path.dirname(yol), exist_ok=True)
            with open(yol, "w") as f:
                f.write(f"# ACB Tahta: açılışta şifre sormadan oturum aç\n[Seat:*]\nautologin-user={kullanici}\nautologin-user-timeout=0\n")
            if not KOK:
                subprocess.call(["groupadd", "-f", "autologin"])
                subprocess.call(["gpasswd", "-a", kullanici, "autologin"], stdout=subprocess.DEVNULL)
        elif os.path.exists(yol):
            os.unlink(yol)
    elif yon == "gdm":
        yol = KOK + "/etc/gdm3/daemon.conf"
        try:
            with open(yol, encoding="utf-8") as f:
                satirlar = f.read().splitlines()
        except Exception:
            satirlar = []
        if satirlar and not os.path.exists(yol + ".acb-yedek"):
            shutil.copy(yol, yol + ".acb-yedek")
        satirlar = [x for x in satirlar if not re.match(r"\s*#?\s*AutomaticLogin(Enable)?\s*=", x)]
        if ac:
            ek = ["AutomaticLoginEnable=true", f"AutomaticLogin={kullanici}"]
            yer = next((i for i, x in enumerate(satirlar) if x.strip() == "[daemon]"), None)
            if yer is None:
                satirlar += ["", "[daemon]"] + ek
            else:
                satirlar[yer + 1:yer + 1] = ek
        os.makedirs(os.path.dirname(yol), exist_ok=True)
        with open(yol, "w", encoding="utf-8") as f:
            f.write("\n".join(satirlar) + "\n")
    elif yon == "sddm":
        yol = KOK + "/etc/sddm.conf.d/zz-acb-tahta.conf"
        if ac:
            os.makedirs(os.path.dirname(yol), exist_ok=True)
            with open(yol, "w") as f:
                f.write(f"[Autologin]\nUser={kullanici}\nRelogin=false\n")
        elif os.path.exists(yol):
            os.unlink(yol)
    else:
        return None
    if ac:
        os.makedirs(os.path.dirname(SIFRESIZ_ISARET), exist_ok=True)
        open(SIFRESIZ_ISARET, "w").close()
    elif os.path.exists(SIFRESIZ_ISARET):
        os.unlink(SIFRESIZ_ISARET)
    return yon


def hesaplar():
    """Tahtadaki gerçek kullanıcı hesapları: [(ad, yönetici_mi)]"""
    try:
        yoneticiler = set(grp.getgrnam("sudo").gr_mem)
    except Exception:
        yoneticiler = set()
    liste = []
    for k in pwd.getpwall():
        if 1000 <= k.pw_uid < 60000 and not k.pw_shell.endswith(("nologin", "false")):
            liste.append((k.pw_name, k.pw_name in yoneticiler))
    return liste


def kilit_hesabi_sor(liste):
    """Kilit ekranının çalışacağı hesabı döndürür ("" = bütün hesaplar)."""
    adlar = [a for a, _ in liste]
    onceki = None
    try:
        with open(KULLANICI_DOSYA) as f:
            onceki = f.read().strip()
    except Exception:
        pass
    if onceki is not None and (onceki == "" or onceki in adlar):
        varsayilan = onceki
    else:   # ilk kurulum: yönetici olmayan ilk hesap (öğretmen hesabı)
        varsayilan = next((a for a, y in liste if not y), oturum_kullanicisi() or (adlar[0] if adlar else ""))
    if len(sys.argv) > 3:
        return sys.argv[3] if sys.argv[3] in adlar else varsayilan
    if not sys.stdin.isatty() or not adlar:
        return varsayilan
    print()
    print("Kilit ekranı hangi hesapta çalışsın?")
    for i, (a, y) in enumerate(liste, 1):
        print(f"  {i}: {a}{'  (yönetici hesabı)' if y else ''}")
    print("  0: Bütün hesaplar")
    ontanim = "0" if varsayilan == "" else str(adlar.index(varsayilan) + 1)
    c = input(f"Seçiminiz [{ontanim}]: ").strip() or ontanim
    if c == "0":
        return ""
    try:
        return adlar[int(c) - 1]
    except Exception:
        return varsayilan


def sifresiz_sor(hesap=""):
    """Dönüş: True (şifresiz aç), False (şifreli kalsın/dönsün), None (dokunma)"""
    if len(sys.argv) > 2:
        return {"e": True, "h": False}.get(sys.argv[2].lower()[:1])
    if not sys.stdin.isatty():
        return None
    simdi = os.path.exists(SIFRESIZ_ISARET)
    print()
    print(f"'{hesap}' hesabı açılışta şifre sormadan açılsın mı?" if hesap else "Tahta açılışta şifre sormadan açılsın mı?")
    print("  E: Şifre sorulmaz, doğrudan karekodlu kilit ekranı gelir (önerilen).")
    print("  H: Açılışta şifre sorulmaya devam eder.")
    c = input(f"Seçiminiz (E/H) [{'E' if simdi else 'H'}]: ").strip().lower()[:1]
    return simdi if c not in ("e", "h") else c == "e"


def sunucuya_kaydet(g, ad):
    """Tahtayı ACB merkezi sunucusuna tanıtır; tahtaya özel anahtarları alır."""
    adres = g["sunucu"].rstrip("/") + "/v1/t/kayit"
    istek = urllib.request.Request(adres, data=json.dumps({"kurulum": g["kurulum"], "ad": ad}).encode(), method="POST",
                                   headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(istek, timeout=20) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as h:
        try:
            neden = json.loads(h.read().decode()).get("hata", "")
        except Exception:
            neden = ""
        sys.exit(f"\nSunucu kaydı kabul etmedi: {neden or h.code}\nPanelden kurulum paketini yeniden indirip tekrar deneyin.")
    except Exception as h:
        sys.exit(f"\nSunucuya ulaşılamadı ({g['sunucu']}).\nTahtanın internete bağlı olduğundan emin olup tekrar deneyin.\nAyrıntı: {h}")


def main():
    if os.geteuid() != 0:
        sys.exit("Bu kurulum yönetici yetkisi ister:  sudo bash kur.sh")

    eski = None
    if os.path.exists(AYAR):
        with open(AYAR, encoding="utf-8") as f:
            eski = json.load(f)

    genel_yol = os.path.join(BURASI, "acb-tahta.json")
    if os.path.exists(genel_yol):
        with open(genel_yol, encoding="utf-8") as f:
            g = json.load(f)
        varsayilan = eski["ad"] if eski else ""
        ad = sys.argv[1] if len(sys.argv) > 1 else input(
            f"Bu tahtanın adı (örn. 5-A){' [' + varsayilan + ']' if varsayilan else ''}: ").strip()
        ad = ad or varsayilan
        if not ad:
            sys.exit("Tahta adı boş olamaz.")
        if g.get("sunucu"):
            if eski and eski.get("sunucu") == g["sunucu"] and eski.get("ad") == ad and eski.get("anahtar"):
                ayar = dict(eski, p=g["p"])        # aynı tahta yeniden kuruluyor: kaydı korunur
            else:
                k = sunucuya_kaydet(g, ad)
                ayar = {"sunucu": g["sunucu"], "p": g["p"], "id": k["id"], "ad": ad, "okul": k.get("okul", ""),
                        "anahtar": k["anahtar"], "kod_anahtari": k["kod_anahtari"]}
                for artik in ("merkez.json", "program.json", "lisans.txt"):
                    try:
                        os.unlink(os.path.join(KOK + "/var/lib/acb-tahta", artik))
                    except OSError:
                        pass
        else:
          tid = eski["id"] if eski and eski.get("ad") == ad else f"{kisalt(ad)}-{secrets.token_hex(2)}"
          ayar = {
            "u": g["u"], "d": g["d"], "p": g["p"], "os": g["os"],
            "id": tid, "ad": ad,
            "ta": imza(g["ys"], "tahta|" + tid),   # sadece bu tahtaya ait yönetici anahtarı
            "pa": imza(g["ys"], "program"),
          }
        os.makedirs(AYAR_DIZIN, exist_ok=True)
        with open(AYAR, "w", encoding="utf-8") as f:
            json.dump(ayar, f, ensure_ascii=False)
        os.chmod(AYAR_DIZIN, 0o700)
        os.chmod(AYAR, 0o600)
    elif eski:
        ayar = eski
        print("acb-tahta.json bulunamadı; mevcut ayar korunarak program güncelleniyor.")
    else:
        sys.exit("acb-tahta.json bulunamadı. Panelden indirdiğiniz dosyayı kur.sh ile aynı klasöre koyun.")

    os.makedirs(HEDEF, exist_ok=True)
    for dosya in ("acb_tahta_servis.py", "acb_tahta_ekran.py", "kaldir.sh"):
        shutil.copy(os.path.join(BURASI, dosya), os.path.join(HEDEF, dosya))
    with open(HEDEF + "/ekran-baslat.sh", "w") as f:
        f.write("#!/bin/sh\n# Kilit ekranı kapanırsa 1 sn içinde yeniden açar\n"
                "K=$(cat /opt/acb-tahta/kullanici 2>/dev/null)\n"
                "# Kilit ekranı yalnızca seçilen hesapta çalışır\n"
                "if [ -n \"$K\" ] && [ \"$(id -un)\" != \"$K\" ]; then exit 0; fi\n"
                "while true; do\n  /usr/bin/python3 /opt/acb-tahta/acb_tahta_ekran.py\n  sleep 1\ndone\n")
    os.chmod(HEDEF + "/ekran-baslat.sh", 0o755)

    with open("/etc/systemd/system/acb-tahta.service", "w") as f:
        f.write("""[Unit]
Description=ACB Tahta servisi
After=network.target

[Service]
ExecStart=/usr/bin/python3 /opt/acb-tahta/acb_tahta_servis.py
Restart=always
RestartSec=2
RuntimeDirectory=acb-tahta
RuntimeDirectoryMode=0755
StateDirectory=acb-tahta

[Install]
WantedBy=multi-user.target
""")
    os.makedirs("/etc/xdg/autostart", exist_ok=True)
    with open("/etc/xdg/autostart/acb-tahta-ekran.desktop", "w") as f:
        f.write("[Desktop Entry]\nType=Application\nName=ACB Tahta\n"
                "Exec=/opt/acb-tahta/ekran-baslat.sh\nNoDisplay=true\nX-GNOME-Autostart-enabled=true\n")

    hesap = kilit_hesabi_sor(hesaplar())
    os.makedirs(os.path.dirname(KULLANICI_DOSYA), exist_ok=True)
    with open(KULLANICI_DOSYA, "w") as f:
        f.write(hesap)
    secim = sifresiz_sor(hesap)
    sifre_notu = f" Kilit ekranı: {hesap + ' hesabında' if hesap else 'bütün hesaplarda'}."
    if secim is not None:
        kullanici = hesap or oturum_kullanicisi()
        if secim and not kullanici:
            sifre_notu += "\n UYARI: Hesap bulunamadı; açılış şifresi ayarı değiştirilmedi."
        else:
            yon = otomatik_giris(kullanici, secim)
            if yon is None:
                sifre_notu += "\n UYARI: Oturum açma ekranı tanınamadı; açılış şifresi ayarı değiştirilmedi."
            elif secim:
                sifre_notu += f"\n Tahta şifre sormadan '{kullanici}' hesabıyla açılacak ({yon})."
            else:
                sifre_notu += "\n Açılışta şifre sorulmaya devam edecek."

    subprocess.call(["systemctl", "daemon-reload"])
    subprocess.call(["systemctl", "enable", "acb-tahta.service"])
    subprocess.call(["systemctl", "restart", "acb-tahta.service"])

    print("\n==============================================")
    print(f" ACB Tahta kuruldu: {ayar['ad']}  (kimlik: {ayar['id']})")
    if sifre_notu:
        print(sifre_notu)
    print(" Tahtayı YENİDEN BAŞLATIN; kilit ekranı açılışta gelir.")
    print("==============================================")


if __name__ == "__main__":
    main()
