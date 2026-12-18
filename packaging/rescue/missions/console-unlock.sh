# what: the box's own screen is unlocked (console PIN lock and lockdown off)
/usr/local/bin/ehs console unlockdown 2>&1 || true
rm -f /etc/easyhotspot/console-lock* 2>/dev/null; echo "  console unlocked"
