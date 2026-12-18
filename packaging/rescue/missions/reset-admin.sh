# what: web admin "@USER@" gets the password shown on the rescue screen, and is switched on again
cd /opt/easyhotspot || exit 1
export EHS_RESCUE_PW='@PASSWORD@' EHS_RESCUE_USER='@USER@'
runuser -u ehs -- venv/bin/python manage.py shell -c "
import os
from django.contrib.auth import get_user_model
U = get_user_model(); name = os.environ['EHS_RESCUE_USER']; pw = os.environ['EHS_RESCUE_PW']
u = U.objects.filter(username=name).first()
if u is None:
    U.objects.create_superuser(name, '', pw); print('created super admin', name)
else:
    u.set_password(pw); u.is_active = True; u.is_superuser = True; u.is_staff = True; u.save(); print('password set for', name)
"
