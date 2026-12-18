# what: DHCP/DNS (dnsmasq) checked, fixed and started again
if [ -f /opt/easyhotspot/packaging/dnsmasq-guard.sh ]; then bash /opt/easyhotspot/packaging/dnsmasq-guard.sh --show; fi
systemctl reset-failed dnsmasq; systemctl restart dnsmasq; sleep 2
systemctl is-active dnsmasq || journalctl -u dnsmasq -n 12 --no-pager -o cat
