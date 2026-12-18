# what: a health report of the running box, kept next to the rescue reports
mkdir -p /var/lib/easyhotspot/rescue-reports
f=/var/lib/easyhotspot/rescue-reports/after-boot-$(date +%Y%m%d-%H%M%S).txt
{ date; systemctl --failed --no-pager; /usr/local/bin/ehs status 2>&1 | head -60; } > "$f" 2>&1
echo "  $f"
