# Regenerate tests/fixtures/taptap_link_scripts.json from a bfoon/taptap checkout:
#   copy core/agent.py, core/agent_inventory.py, core/sticky.py into /tmp/ttsrc/ttc/ (with stub models), then
#   python tests/fixtures/make_taptap_scripts.py tests/fixtures/taptap_link_scripts.json
"""Builds TapTap Link scripts with TapTap's own code (bfoon/taptap core/agent.py) for EasyHotSpot's tests."""
import json, sys, types
sys.path.insert(0, '/tmp/ttsrc')
from django.conf import settings
settings.configure(SECRET_KEY='taptap-test-secret', CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
import ttc._stub
from ttc import agent as A, agent_inventory as INV

URL, CHECK = 'https://taptap.example', 'yes-without-crl'
biz = types.SimpleNamespace(sticky_sessions=True, sticky_keepalive='2h')
n = [100]
def cmd(kind_, **params):
    kind = kind_
    n[0] += 1
    return types.SimpleNamespace(pk=n[0], kind=kind, params=params, router_id=7, router=types.SimpleNamespace(business=biz))

cases = {}
def case(name, *cmds):
    parts = []
    if any(c.kind == 'inventory_piece' for c in cmds):
        parts.append(INV.send_function())
    parts += [A.wrap(c, URL, CHECK) for c in cmds]
    cases[name] = {'script': '\n'.join(parts), 'ids': [c.pk for c in cmds], 'nonces': [A.nonce(c) for c in cmds],
                   'kinds': [c.kind for c in cmds]}

prof = {'name': 'TT Day', 'shared': 2, 'rate': '2M/6M'}
case('voucher_batch', cmd('hotspot_users', profiles=[prof, {'name': 'taptap-unlimited-1', 'shared': 1}],
                          sticky={'keepalive-timeout': '2h', 'idle-timeout': 'none'},
                          users=[{'n': 'AB12CD', 'prof': 'TT Day', 'lim': '1d'},
                                 {'n': 'ZX98YT', 'prof': 'TT Day', 'lim': '1d', 'dis': True},
                                 {'n': 'member1', 'prof': 'TT Day', 'pw': 's3cret', 'c': 'TapTap member'},
                                 {'n': 'UNL777', 'prof': 'taptap-unlimited-1'}]))
case('voucher_batch_again', cmd('hotspot_users', profiles=[prof],
                                users=[{'n': 'AB12CD', 'prof': 'TT Day', 'lim': '1d', 'add': 7200},
                                       {'n': 'THIS-CODE-IS-FAR-TOO-LONG-FOR-A-HOTSPOT-USER-NAME', 'prof': 'Missing profile'}]))
case('extend', cmd('hotspot_user_extend', name='AB12CD', hours=5))
case('extend_total', cmd('hotspot_user_extend', name='AB12CD', seconds=3600, total=True))
case('disable', cmd('hotspot_users_disable', names=['AB12CD', 'UNL777'], disabled=True))
case('enable', cmd('hotspot_users_disable', names=['AB12CD', 'UNL777'], disabled=False))
case('expire', cmd('hotspot_users_disable', names=['UNL777'], disabled=True, reason='expired', macs=['AA:BB:CC:DD:EE:01']))
case('rename', cmd('hotspot_user_rename', name='AB12CD', new_name='NEW123', password=True))
case('repass', cmd('hotspot_users_repass', names=['NEW123']))
case('limit', cmd('hotspot_users_limit', profiles=[prof], users=[{'n': 'NEW123', 'lim': '3h', 'prof': 'TT Day'}]))
case('limit_missing', cmd('hotspot_users_limit', profiles=[], users=[{'n': 'NOPE00', 'lim': '3h'}]))
case('heal', cmd('hotspot_users_heal', profiles=[prof], users=[{'n': 'NEW123', 'prof': 'TT Day', 'lim': '1d'}]))
case('user_profile', cmd('hotspot_user_profile', name='NEW123', profile='TT Week', shared=3, rate='5M/10M'))
case('profile_set', cmd('hotspot_profile_set', profile='TT Week', shared=4, rate='3M/8M'))
case('profile_shared', cmd('hotspot_profile_shared', profile='TT Week', shared=5))
case('users_profile', cmd('hotspot_users_profile', profile={'name': 'TT Month', 'shared': 1}, names=['NEW123']))
case('mac_lock', cmd('hotspot_user_mac', name='NEW123', mac='AA:BB:CC:DD:EE:02'))
case('mac_unlock', cmd('hotspot_user_mac', name='NEW123', mac='00:00:00:00:00:00'))
case('unlock_all', cmd('hotspot_mac_unlock_all'))
case('kick_mac', cmd('hotspot_kick_mac', mac='AA:BB:CC:DD:EE:03'))
case('disconnect', cmd('disconnect', user='NEW123'))
case('binding', cmd('binding_upsert', mac='AA:BB:CC:DD:EE:04', type='bypassed', comment='Owner phone'))
case('binding_off', cmd('binding_set', mac='AA:BB:CC:DD:EE:04', enabled=False))
case('user_set', cmd('hotspot_user_set', name='NEW123', disabled=True))
case('remove_one', cmd('hotspot_user_remove', name='NEW123'))
case('remove_many', cmd('hotspot_users_remove', names=['member1', 'GONE99']))
case('profile_remove', cmd('hotspot_profile_remove', name='TT Month'))
case('ping', cmd('ping'))
case('sticky', cmd('hotspot_sticky', on=True, keepalive='2h'))
case('inventory', *[cmd('inventory_piece', kind=k, job_id=1) for k in
                    ('hotspot_user_profiles', 'hotspot_users', 'active_users', 'hotspot_ip_bindings', 'system_identity',
                     'system_resources', 'interfaces', 'interface_stats', 'dhcp_gateways', 'ip_addresses', 'routes',
                     'wireless_registrations', 'traffic_dns', 'traffic_conns', 'share_lists', 'dhcp_leases', 'neighbors')])
case('limit_q', cmd('limit', name='10.20.0.50', up=1, down=4))
case('unlimit_q', cmd('unlimit', name='10.20.0.50'))
case('speed_q', cmd('speed_queues', set=[['TTSPD-1-2', '10.20.0.51', '512k/2048k']], remove=[]))
case('port_off', cmd('port_off_for', name='ether5', minutes=15))
case('reboot', cmd('reboot'))
cases['turbo'] = {'script': A.TURBO_LINE, 'ids': [], 'nonces': [], 'kinds': []}
json.dump({'url': URL, 'cases': cases}, open(sys.argv[1], 'w'), indent=1)
print(len(cases), 'cases')
