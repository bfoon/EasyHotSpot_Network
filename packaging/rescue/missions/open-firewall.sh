# what: the box's firewall is emptied once (locked out of the web page) — Apply from the web page puts it back
sleep 30
nft list ruleset > /var/log/easyhotspot/rescue-ruleset-before.nft 2>/dev/null
nft flush ruleset && echo "  firewall emptied: open http://<box address>/ and press Apply to bring it back"
