#!/bin/bash
# ACB Tahta'yı bu tahtadan kaldırır.  Kullanım:  sudo bash /opt/acb-tahta/kaldir.sh
if [ "$(id -u)" != "0" ]; then echo "Şöyle çalıştırın:  sudo bash /opt/acb-tahta/kaldir.sh"; exit 1; fi
systemctl disable --now acb-tahta.service 2>/dev/null
rm -f /etc/systemd/system/acb-tahta.service /etc/xdg/autostart/acb-tahta-ekran.desktop
systemctl daemon-reload
pkill -f ekran-baslat.sh 2>/dev/null
pkill -f acb_tahta_ekran.py 2>/dev/null
# açılış şifresini eski haline döndür
rm -f /etc/lightdm/lightdm.conf.d/zz-acb-tahta.conf /etc/sddm.conf.d/zz-acb-tahta.conf
[ -f /etc/gdm3/daemon.conf ] && sed -i -E '/^\s*AutomaticLogin(Enable)?\s*=/d' /etc/gdm3/daemon.conf
rm -rf /opt/acb-tahta /etc/acb-tahta /var/lib/acb-tahta
echo "ACB Tahta kaldırıldı. Tahta açılışta yeniden şifre soracak."
