"""Builds a pcap of attacks for EasyHotSpot's built-in Suricata rules; running Suricata on it
produced tests/fixtures/eve_sample.json.   python make_ids_pcap.py out.pcap"""
import sys

from scapy.all import BOOTP, DHCP, IP, TCP, UDP, Ether, Raw, wrpcap

GW, CLIENT, BAD, WAN_IP, ATTACKER = "10.20.0.1", "10.20.0.50", "10.20.0.99", "192.168.1.125", "203.0.113.66"
pk = []
t = [1764900000.0]


def add(p):
    t[0] += 0.01
    p.time = t[0]
    pk.append(p)


def tcp_session(src, sport, dst, dport, payload, ether_src="02:00:00:00:00:50"):
    e = Ether(src=ether_src, dst="02:00:00:00:00:01")
    add(e / IP(src=src, dst=dst) / TCP(sport=sport, dport=dport, flags="S", seq=1000))
    add(Ether(dst=ether_src) / IP(src=dst, dst=src) / TCP(sport=dport, dport=sport, flags="SA", seq=5000, ack=1001))
    add(e / IP(src=src, dst=dst) / TCP(sport=sport, dport=dport, flags="A", seq=1001, ack=5001))
    add(e / IP(src=src, dst=dst) / TCP(sport=sport, dport=dport, flags="PA", seq=1001, ack=5001) / Raw(payload))
    add(Ether(dst=ether_src) / IP(src=dst, dst=src) / TCP(sport=dport, dport=sport, flags="A", seq=5001, ack=1001 + len(payload)))


# 1 rogue DHCP server on the hotspot
add(Ether(src="02:00:00:00:00:99", dst="ff:ff:ff:ff:ff:ff") / IP(src=BAD, dst="255.255.255.255") / UDP(sport=67, dport=68)
    / BOOTP(op=2, yiaddr="10.20.0.77", chaddr=b"\x02\x00\x00\x00\x00\x50") / DHCP(options=[("message-type", "offer"), "end"]))
# 2 telnet scan from an infected client
for i in range(30):
    add(Ether(src="02:00:00:00:00:50") / IP(src=CLIENT, dst=f"198.51.100.{i + 1}") / TCP(sport=40000 + i, dport=23, flags="S"))
# 3 crypto-mining (stratum)
tcp_session(CLIENT, 41000, "198.51.100.200", 3333,
            b'{"id":1,"method":"mining.subscribe","params":["cpuminer/2.5"]}\n')
# 4 web scanner hitting the box from the internet
tcp_session(ATTACKER, 52000, WAN_IP, 80, b"GET /admin HTTP/1.1\r\nHost: x\r\nUser-Agent: sqlmap/1.7\r\n\r\n",
            ether_src="02:00:00:00:00:66")
# 5 SSH brute force against the box
for i in range(15):
    add(Ether(src="02:00:00:00:00:66") / IP(src=ATTACKER, dst=WAN_IP) / TCP(sport=53000 + i, dport=22, flags="S"))
wrpcap(sys.argv[1], pk)
print(len(pk), "packets")
