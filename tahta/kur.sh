#!/bin/bash
# ACB Tahta - Pardus ETAP 23 kurulumu.  Kullanım:  sudo bash kur.sh
set -e
cd "$(dirname "$0")"
if [ "$(id -u)" != "0" ]; then echo "Şöyle çalıştırın:  sudo bash kur.sh"; exit 1; fi

APT="apt-get -o DPkg::Lock::Timeout=1800"        # tahta kendi güncellemesini yapıyorsa bitmesini bekler (en çok 30 dk)
GEREKLI="python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 python3-qrcode xdg-user-dirs"

kurulu() { [ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null)" = "install ok installed" ]; }
# Yalnızca gerçekten eksik olanlar kurulur. Kurulu paketleri yükseltmeye çalışmak, paket deposu eskimiş
# tahtalarda kurulumu gereksiz yere durduruyordu.
eksikler() { local p l=""; for p in $GEREKLI; do kurulu "$p" || l="$l $p"; done; echo $l; }
tarayici_var() { local t; for t in chromium chromium-browser google-chrome; do command -v $t >/dev/null && return 0; done; return 1; }

EKSIK="$(eksikler)"
EK=""                                              # video için; kurulamazsa kurulum yine sürer
kurulu mpv || command -v mpv >/dev/null || EK="mpv"
tarayici_var || EK="$EK chromium"

if [ -z "$EKSIK$EK" ]; then
  echo "Gerekli paketlerin hepsi kurulu."
else
  if ! flock -n /var/lib/dpkg/lock-frontend true 2>/dev/null; then
    echo "Tahta şu an sistem güncellemesi yapıyor. Bitmesi bekleniyor; lütfen tahtayı KAPATMAYIN..."
  fi
  echo "Eksik paketler kuruluyor (internet gerekir): $EKSIK $EK"
  $APT update -q || true
  for deneme in 1 2 3; do
    EKSIK="$(eksikler)"
    [ -z "$EKSIK" ] && break
    if [ $deneme -gt 1 ]; then
      echo "Paketler kurulamadı; 20 saniye sonra yeniden denenecek ($deneme/3)..."
      sleep 20
      $APT update -q || true
    fi
    $APT install -y $EKSIK || true
  done
  EKSIK="$(eksikler)"
  if [ -n "$EKSIK" ]; then
    echo
    echo "KURULUM YAPILAMADI. Şu paketler kurulamadı: $EKSIK"
    echo "Tahtanın internetini denetleyin, birkaç dakika sonra yeniden deneyin."
    exit 1
  fi
  for p in $EK; do
    $APT install -y $p || echo "UYARI: $p kurulamadı; videolar tahtadaki öbür oynatıcı ya da tarayıcıyla açılacak."
  done
fi

python3 kur.py "$@"

echo
echo "Ortam bilgisi (sorun olursa bu ekranın fotoğrafını bilgi@acbtahta.com adresine gönderin):"
loginctl list-sessions --no-legend 2>/dev/null | while read -r s rest; do
  echo "  oturum $s: tür=$(loginctl show-session "$s" -p Type --value) masaüstü=$(loginctl show-session "$s" -p Desktop --value)"
done
for p in mpv vlc chromium google-chrome firefox firefox-esr; do command -v $p >/dev/null && echo "  var: $p"; done
echo "  adres: $(hostname -I 2>/dev/null)"
if ! flock -n /var/lib/dpkg/lock-frontend true 2>/dev/null; then
  echo
  echo "!!! DİKKAT: Sistem güncellemesi hâlâ sürüyor. Bitene kadar tahtayı KAPATMAYIN ve yeniden başlatmayın."
fi
