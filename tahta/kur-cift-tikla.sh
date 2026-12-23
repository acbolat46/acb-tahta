#!/bin/bash
# ACB Tahta - çift tıklamayla kurulum. Uçbirim yazmaya gerek bırakmaz; yalnızca parola ve tahta adı sorar.
BURASI="$(dirname "$(readlink -f "$0")")"
cd "$BURASI" || exit 1

# Komut var mı ve yönetici yetkisi alabiliyor mu (sahibi root, setuid izni duruyor)?
yetkili() { local y; y="$(command -v "$1")" && [ "$(stat -L -c %u "$y")" = "0" ] && [ -u "$y" ]; }
bitir() { echo; read -r -p "Pencereyi kapatmak için Enter'a basın..." _; }

# 1) Zaten bir uçbirim penceresindeysek doğrudan kur
if [ -t 0 ] && [ -t 1 ]; then
  echo "=== ACB Tahta kurulumu ==="
  echo "Yönetici parolası sorulacak (yazarken görünmez)."
  echo
  # Bazı tahtalarda sudo dosyasının izni bozulmuş oluyor; o zaman aynı işi pkexec yapar.
  if yetkili sudo; then sudo bash "$BURASI/kur.sh"
  elif yetkili pkexec; then pkexec bash "$BURASI/kur.sh"
  else
    echo "KURULUM YAPILAMADI: Bu tahtada Pardus'un yönetici komutları (sudo, pkexec) bozulmuş."
    echo "Sorun ACB Tahta'dan değil, tahtanın sisteminden kaynaklanıyor; Pardus'un onarılması gerekir."
    bitir; exit 1
  fi
  KOD=$?
  if [ $KOD -ne 0 ]; then
    echo
    echo "!!! Kurulum tamamlanmadı. Birkaç dakika sonra \"ACB Tahta Kur\"a yeniden tıklayın."
    echo "    Yine olmazsa bu ekranın fotoğrafını bilgi@acbtahta.com adresine gönderin."
  fi
  bitir
  exit $KOD
fi

# 2) Uçbirim yoksa bir uçbirim penceresi açıp kendimizi orada çalıştır
if command -v gnome-terminal >/dev/null; then exec gnome-terminal -- bash "$BURASI/kur-cift-tikla.sh"; fi
for t in x-terminal-emulator xfce4-terminal mate-terminal konsole xterm; do
  if command -v "$t" >/dev/null; then exec "$t" -e bash "$BURASI/kur-cift-tikla.sh"; fi
done

# 3) Hiç uçbirim bulunamadıysa pencereli yoldan kur
if command -v pkexec >/dev/null && command -v zenity >/dev/null; then
  AD=$(zenity --entry --title="ACB Tahta Kurulumu" --text="Bu tahtanın adı (örn. 5-A):") || exit 0
  [ -z "$AD" ] && exit 0
  SIFRESIZ=h
  zenity --question --title="ACB Tahta Kurulumu" --text="Tahta açılışta şifre sormadan açılsın mı?\n(Önerilen: Evet — doğrudan karekodlu kilit ekranı gelir.)" && SIFRESIZ=e
  if pkexec bash "$BURASI/kur.sh" "$AD" "$SIFRESIZ" > /tmp/acb-tahta-kurulum.log 2>&1; then
    zenity --info --title="ACB Tahta" --text="Kurulum tamamlandı. Tahtayı yeniden başlatın."
  else
    zenity --error --title="ACB Tahta" --text="Kurulum başarısız. Ayrıntı: /tmp/acb-tahta-kurulum.log"
  fi
fi
