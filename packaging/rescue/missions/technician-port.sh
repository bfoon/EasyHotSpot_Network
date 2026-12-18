# what: technician address 192.168.250.1/24 on every cable port, and the box's firewall opened for it (until the next Apply)
for d in /sys/class/net/*; do
  [ -e "$d/device" ] && [ ! -d "$d/wireless" ] || continue
  n=$(basename "$d"); ip link set "$n" up 2>/dev/null
  ip addr add 192.168.250.1/24 dev "$n" 2>/dev/null && { echo "  $n: 192.168.250.1/24"; break; }
done
sleep 20                                         # the agent puts its rules in place first
nft insert rule inet ehs input ip saddr 192.168.250.0/24 accept 2>/dev/null \
  || nft add table inet ehs_rescue \; add chain inet ehs_rescue input '{ type filter hook input priority -300; }' \; \
         add rule inet ehs_rescue input ip saddr 192.168.250.0/24 accept
echo "  Plug a laptop into a cable port, give it 192.168.250.2 / 255.255.255.0, open http://192.168.250.1/"
