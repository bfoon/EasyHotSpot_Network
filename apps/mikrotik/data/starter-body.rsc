# ---------- nothing to change below this line ----------
:delay 10s
:log info "EHS starter: begin"
:put "EHS starter: begin"
/system identity set name=$routerName

# ===== 1. interface lists: WAN (internet lines), LAN (everything inside), MGMT (who may manage the router)
:foreach l in={"WAN";"LAN";"MGMT"} do={
  :if ([:len [/interface list find name=$l]] = 0) do={ /interface list add name=$l comment="EHS setup" }
}
/interface list member remove [find comment="EHS setup"]
/interface list member add list=WAN interface=$wan1Port comment="EHS setup"
:if ($wan2Port != "") do={ /interface list member add list=WAN interface=$wan2Port comment="EHS setup" }

# ===== 2. bridges: customers (hotspot) and management; the box keeps its own port
:if ([:len [/interface bridge find name=bridge-hotspot]] = 0) do={
  /interface bridge add name=bridge-hotspot comment="EHS setup: customers"
}
:if ([:len [/interface bridge find name=bridge-admin]] = 0) do={
  /interface bridge add name=bridge-admin comment="EHS setup: management"
}
:foreach p in=[:toarray $hsPorts] do={
  /interface bridge port remove [find interface=$p]
  /interface bridge port add bridge=bridge-hotspot interface=$p comment="EHS setup"
}
:if ($adminPort != "") do={
  /interface bridge port remove [find interface=$adminPort]
  /interface bridge port add bridge=bridge-admin interface=$adminPort comment="EHS setup"
}
:foreach p in={$boxPort;$wan1Port;$wan2Port} do={
  :if ($p != "") do={ /interface bridge port remove [find interface=$p] }
}
/interface list member add list=LAN interface=bridge-hotspot comment="EHS setup"
/interface list member add list=LAN interface=bridge-admin comment="EHS setup"
/interface list member add list=LAN interface=$boxPort comment="EHS setup"
/interface list member add list=MGMT interface=bridge-admin comment="EHS setup"
/interface list member add list=MGMT interface=$boxPort comment="EHS setup"

# ===== 3. addresses
/ip address remove [find comment~"^EHS setup"]
/ip address add address=$hsAddr interface=bridge-hotspot comment="EHS setup: customers"
/ip address add address=$adminAddr interface=bridge-admin comment="EHS setup: management"
/ip address add address=$boxAddr interface=$boxPort comment="EHS setup: the EasyHotSpot box"

# ===== 4. internet lines (DHCP from the ISP routers; line 2 is the backup in the main table)
/ip dhcp-client remove [find comment="EHS setup"]
/ip dhcp-client remove [find interface=$wan1Port]
/ip dhcp-client add interface=$wan1Port add-default-route=yes default-route-distance=1 use-peer-dns=no use-peer-ntp=no comment="EHS setup" disabled=no
:if ($wan2Port != "") do={
  /ip dhcp-client remove [find interface=$wan2Port]
  /ip dhcp-client add interface=$wan2Port add-default-route=yes default-route-distance=2 use-peer-dns=no use-peer-ntp=no comment="EHS setup" disabled=no
}

# ===== 5. DNS that doesn't depend on an ISP; the router answers its customers
/ip dns set servers=[:toarray $dns] allow-remote-requests=yes cache-size=10240KiB
/ip dns static remove [find comment="EHS setup"]

# ===== 6. addresses for customers and for the management laptop
:do { /ip hotspot remove [find name=hotspot1] } on-error={}
:do { /ip dhcp-server remove [find name=hs-dhcp] } on-error={}
:do { /ip dhcp-server remove [find name=admin-dhcp] } on-error={}
/ip dhcp-server network remove [find comment="EHS setup"]
:do { /ip pool remove [find name=hs-pool] } on-error={}
:do { /ip pool remove [find name=admin-pool] } on-error={}
/ip pool add name=hs-pool ranges=$hsPool comment="EHS setup"
/ip dhcp-server add name=hs-dhcp interface=bridge-hotspot address-pool=hs-pool lease-time=1h disabled=no comment="EHS setup"
/ip dhcp-server network add address=$hsNet gateway=$hsGw dns-server=$hsGw comment="EHS setup"
/ip pool add name=admin-pool ranges=$adminPool comment="EHS setup"
/ip dhcp-server add name=admin-dhcp interface=bridge-admin address-pool=admin-pool lease-time=1d disabled=no comment="EHS setup"
/ip dhcp-server network add address=$adminNet gateway=$adminGw dns-server=$adminGw comment="EHS setup"

# ===== 7. the hotspot: login page, remembered devices
:do { /ip hotspot profile remove [find name=hs-profile] } on-error={}
/ip hotspot profile add name=hs-profile hotspot-address=$hsGw dns-name=$loginName html-directory=hotspot login-by=cookie,http-chap,http-pap,mac-cookie use-radius=no http-cookie-lifetime=3d
/ip hotspot add name=hotspot1 interface=bridge-hotspot address-pool=hs-pool profile=hs-profile disabled=no
/ip hotspot user profile set [find default=yes] shared-users=1 add-mac-cookie=yes mac-cookie-timeout=3d keepalive-timeout=2m
:if ([:len [/file find name="hotspot/login.html"]] = 0) do={
  :do { /ip hotspot reset-html hotspot1 } on-error={ :log warning "EHS starter: no login pages yet - push them from TapTap or the box" }
}

# ===== 8. internet for the customers, the router closed to the internet
/ip firewall nat remove [find comment~"^EHS setup"]
/ip firewall nat add chain=srcnat out-interface-list=WAN action=masquerade comment="EHS setup: internet for the customers"
/ip firewall filter remove [find comment~"^EHS setup"]
/ip firewall filter add chain=input connection-state=established,related,untracked action=accept comment="EHS setup: replies"
/ip firewall filter add chain=input connection-state=invalid action=drop comment="EHS setup: broken packets"
/ip firewall filter add chain=input protocol=icmp action=accept comment="EHS setup: ping"
/ip firewall filter add chain=input in-interface-list=WAN action=drop comment="EHS setup: nothing else from the internet"
/ip firewall filter add chain=forward connection-state=invalid action=drop comment="EHS setup: broken packets"

# ===== 9. who may manage the router: the laptop port and the box; customers only see the login page
/ip service set telnet disabled=yes
/ip service set ftp disabled=yes
/ip service set api-ssl disabled=yes
/ip service set www disabled=no available-from=[:toarray "$adminNet,$hsNet,$boxNet"]
/ip service set winbox available-from=[:toarray "$adminNet,$boxNet"]
/ip service set ssh available-from=[:toarray "$adminNet,$boxNet"]
/ip service set api disabled=no available-from=[:toarray "$boxNet"]
/ip neighbor discovery-settings set discover-interface-list=MGMT
/tool mac-server set allowed-interface-list=MGMT
/tool mac-server mac-winbox set allowed-interface-list=MGMT

# ===== 10. two lines: shared per logged-in customer, each one the other's backup
/ip firewall mangle remove [find comment~"EHS-LB"]
/ip route remove [find comment~"EHS-LB"]
/routing table remove [find comment~"EHS-LB"]
/interface list member remove [find list=EHS-WAN]
/interface list remove [find name=EHS-WAN]
/ip firewall address-list remove [find list=ehs-local]
:if ($wan2Port != "" && $wan1Gw != "" && $wan2Gw != "") do={
  /interface list add name=EHS-WAN comment="EHS-LB"
  /interface list member add list=EHS-WAN interface=$wan1Port
  /interface list member add list=EHS-WAN interface=$wan2Port
  :foreach n in={"10.0.0.0/8";"172.16.0.0/12";"192.168.0.0/16";"100.64.0.0/10"} do={
    /ip firewall address-list add list=ehs-local address=$n
  }
  /routing table add name=to-isp1 fib comment="EHS-LB"
  /routing table add name=to-isp2 fib comment="EHS-LB"
  /ip firewall mangle
  add chain=prerouting in-interface=$wan1Port connection-mark=no-mark action=mark-connection new-connection-mark=isp1-conn passthrough=yes comment="EHS-LB came in on ISP1"
  add chain=prerouting in-interface=$wan2Port connection-mark=no-mark action=mark-connection new-connection-mark=isp2-conn passthrough=yes comment="EHS-LB came in on ISP2"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=no-mark per-connection-classifier=both-addresses:2/0 action=mark-connection new-connection-mark=isp1-conn passthrough=yes comment="EHS-LB customers half 1"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=no-mark per-connection-classifier=both-addresses:2/1 action=mark-connection new-connection-mark=isp2-conn passthrough=yes comment="EHS-LB customers half 2"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=isp1-conn action=mark-routing new-routing-mark=to-isp1 passthrough=no comment="EHS-LB out ISP1 customers"
  add chain=prerouting in-interface=bridge-hotspot hotspot=auth dst-address-list=!ehs-local dst-address-type=!local connection-mark=isp2-conn action=mark-routing new-routing-mark=to-isp2 passthrough=no comment="EHS-LB out ISP2 customers"
  add chain=output dst-address-list=!ehs-local connection-mark=isp1-conn action=mark-routing new-routing-mark=to-isp1 passthrough=no comment="EHS-LB router replies ISP1"
  add chain=output dst-address-list=!ehs-local connection-mark=isp2-conn action=mark-routing new-routing-mark=to-isp2 passthrough=no comment="EHS-LB router replies ISP2"
  add chain=forward protocol=tcp tcp-flags=syn action=change-mss new-mss=clamp-to-pmtu passthrough=yes comment="EHS-LB MSS clamp"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan1Gw routing-table=to-isp1 distance=1 check-gateway=ping comment="EHS-LB isp1 main"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan2Gw routing-table=to-isp1 distance=2 check-gateway=ping comment="EHS-LB isp2 backup"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan2Gw routing-table=to-isp2 distance=1 check-gateway=ping comment="EHS-LB isp2 main"
  /ip route add dst-address=0.0.0.0/0 gateway=$wan1Gw routing-table=to-isp2 distance=2 check-gateway=ping comment="EHS-LB isp1 backup"
}

# ===== 11. the router's own Wi-Fi on the hotspot (RouterOS 7 wifi package; skipped on routers without it)
:if ($wifi = "yes") do={
  :do {
    :do { /interface wifi security remove [find name="hs-open"] } on-error={}
    :do { /interface wifi datapath remove [find name="hs-path"] } on-error={}
    :do { /interface wifi configuration remove [find name="hs-wifi"] } on-error={}
    /interface wifi security add name=hs-open authentication-types=""
    /interface wifi datapath add name=hs-path bridge=bridge-hotspot client-isolation=yes
    /interface wifi configuration add name=hs-wifi mode=ap ssid=$ssid security=hs-open datapath=hs-path
    :do { /interface wifi configuration set [find name="hs-wifi"] country=$country } on-error={ :log warning "EHS starter: Wi-Fi country not set" }
    :foreach w in=[/interface wifi find where !master-interface] do={
      /interface bridge port remove [find interface=[/interface wifi get $w name]]
      /interface wifi set $w configuration=hs-wifi disabled=no
    }
  } on-error={ :log warning "EHS starter: Wi-Fi skipped (no wifi package, or the radios refused)"; :put "Wi-Fi skipped" }
}

# ===== 12. session keeper: a dropped customer is logged back in by itself (the box takes it over later)
/system scheduler remove [find name=ehs-session-keeper]
/system script remove [find name=ehs-session-keeper]
:if ($keeper = "yes") do={
  /system script add name=ehs-session-keeper comment="EasyHotSpot: session keeper" source={
:local radius false
:global ehsKeep
:if ([:typeof $ehsKeep] != "array") do={ :set ehsKeep [:toarray ""] }
:local fresh [:toarray ""]
:foreach k,v in=$ehsKeep do={
  :local act [:len [/ip hotspot active find where mac-address=$k]]
  :local ck [:len [/ip hotspot cookie find where mac-address=$k]]
  :if ($act = 0 && $ck > 0) do={ :set ($fresh->$k) $v }
}
:set ehsKeep $fresh
:foreach h in=[/ip hotspot host find where authorized=no bypassed=no] do={
  :local mac [/ip hotspot host get $h mac-address]
  :local ip [/ip hotspot host get $h address]
  :local c [/ip hotspot cookie find where mac-address=$mac]
  :if ([:len $c] > 0 && [:len $ip] > 0) do={
    :local n ($ehsKeep->$mac)
    :if ([:typeof $n] != "num") do={ :set n 0 }
    :set n ($n + 1)
    :set ($ehsKeep->$mac) $n
    :if ($n <= 3 || ($n % 8) = 0) do={
      :local u [/ip hotspot cookie get [:pick $c 0] user]
      :local pw $u
      :local uid [/ip hotspot user find where name=$u]
      :if ([:len $uid] > 0) do={ :set pw [/ip hotspot user get [:pick $uid 0] password] }
      :if ($radius && ($n % 2) = 0) do={ :set u $mac; :set pw "" }
      :do { /ip hotspot active login user=$u password=$pw mac-address=$mac ip=$ip } on-error={}
    }
  }
}
}
  /system script set [find name=ehs-session-keeper] policy=read,write,test,sensitive
  /system scheduler add name=ehs-session-keeper interval=15s on-event="/system script run ehs-session-keeper" policy=read,write,test,sensitive comment="EasyHotSpot: session keeper"
}

# ===== done
:log info "EHS starter: done"
:put "EHS starter: done. Now set the users (see the guide), then add the router on the EasyHotSpot box."
/ip address print where comment~"EHS setup"
/ip dhcp-client print
/ip hotspot print
}
