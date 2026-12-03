#!/bin/bash
# ACB Tahta - Pardus ETAP 23 kurulumu.  Kullanım:  sudo bash kur.sh
set -e
cd "$(dirname "$0")"
if [ "$(id -u)" != "0" ]; then echo "Şöyle çalıştırın:  sudo bash kur.sh"; exit 1; fi

# Tahta o an kendi güncellemesini yapıyorsa bitmesini bekle (en çok 30 dk)
APT="apt-get -o DPkg::Lock::Timeout=1800"
if ! flock -n /var/lib/dpkg/lock-frontend true 2>/dev/null; then
  echo "Tahta şu an sistem güncellemesi yapıyor. Bitmesi bekleniyor; lütfen tahtayı KAPATMAYIN..."
fi
echo "Gerekli paketler kuruluyor (internet gerekir)..."
$APT update -q || true
$APT install -y python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 python3-qrcode xdg-user-dirs
# Video için: kendi dosyalarınızı mpv oynatır, internet videolarını tam ekran tarayıcı açar.
$APT install -y mpv || echo "UYARI: mpv kurulamadı; video dosyaları varsayılan oynatıcıyla açılacak."
if ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null && ! command -v google-chrome >/dev/null; then
  $APT install -y chromium || echo "UYARI: chromium kurulamadı; internet videoları Firefox ile açılacak."
fi

python3 kur.py "$@"

echo
echo "Ortam bilgisi (sorun olursa bunu Claude'a iletin):"
loginctl list-sessions --no-legend 2>/dev/null | while read -r s rest; do
  echo "  oturum $s: tür=$(loginctl show-session "$s" -p Type --value) masaüstü=$(loginctl show-session "$s" -p Desktop --value)"
done
for p in mpv vlc chromium google-chrome firefox firefox-esr; do command -v $p >/dev/null && echo "  var: $p"; done
echo "  adres: $(hostname -I 2>/dev/null)"
if ! flock -n /var/lib/dpkg/lock-frontend true 2>/dev/null; then
  echo
  echo "!!! DİKKAT: Sistem güncellemesi hâlâ sürüyor. Bitene kadar tahtayı KAPATMAYIN ve yeniden başlatmayın."
fi
