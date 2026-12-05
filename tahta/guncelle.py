#!/usr/bin/env python3
# ACB Tahta - uzaktan güncellemenin tahtadaki son adımı (root, ayrı bir systemd biriminde çalışır).
# İndirilen ve imzası doğrulanmış yeni sürümü kurar; yeni sürüm ayağa kalkmazsa eskisine geri döner.
import os, sys, json, time, shutil, subprocess

BURASI = os.path.dirname(os.path.abspath(__file__))
KOK = os.environ.get("ACB_KOK", "")                 # yalnızca denemeler için
HEDEF = KOK + "/opt/acb-tahta"
YEDEK = HEDEF + "/onceki"
VERI = os.environ.get("ACB_VERI", KOK + "/var/lib/acb-tahta")
SOKET = os.environ.get("ACB_SOKET", KOK + "/run/acb-tahta/soket")
YEDEKLENEN = ("acb_tahta_servis.py", "acb_tahta_ekran.py", "kaldir.sh", "ekran-baslat.sh")


def yedekle():
    shutil.rmtree(YEDEK, ignore_errors=True)
    os.makedirs(YEDEK, exist_ok=True)
    for ad in YEDEKLENEN:
        if os.path.exists(os.path.join(HEDEF, ad)):
            shutil.copy2(os.path.join(HEDEF, ad), os.path.join(YEDEK, ad))


def geri_al():
    for ad in YEDEKLENEN:
        if os.path.exists(os.path.join(YEDEK, ad)):
            shutil.copy2(os.path.join(YEDEK, ad), os.path.join(HEDEF, ad))


def servis_ayakta():
    try:
        etkin = subprocess.call(["systemctl", "is-active", "--quiet", "acb-tahta.service"]) == 0
    except Exception:
        etkin = False
    return etkin and os.path.exists(SOKET)


def saglikli(bekle=time.sleep, denetim=servis_ayakta):
    """Yeni servis açılıp en az ~15 sn ayakta kalıyor mu? (Açılır açılmaz çöken sürümü yakalar.)"""
    for _ in range(12):
        bekle(2)
        if denetim():
            break
    else:
        return False
    for _ in range(3):
        bekle(5)
        if not denetim():
            return False
    return True


def sonuc_yaz(surum, sonuc):
    try:
        os.makedirs(VERI, exist_ok=True)
        with open(os.path.join(VERI, "guncelleme.json"), "w", encoding="utf-8") as f:
            json.dump({"surum": surum, "sonuc": sonuc, "z": int(time.time())}, f, ensure_ascii=False)
    except Exception:
        pass


def main():
    surum = sys.argv[1] if len(sys.argv) > 1 else "?"
    yedekle()
    kod = subprocess.call([sys.executable, os.path.join(BURASI, "kur.py")], stdin=subprocess.DEVNULL)
    if kod == 0 and saglikli():
        sonuc_yaz(surum, "tamam")
        return 0
    geri_al()
    subprocess.call(["systemctl", "restart", "acb-tahta.service"])
    sonuc_yaz(surum, "geri alındı")
    return 1


if __name__ == "__main__":
    sys.exit(main())
