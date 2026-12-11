from django.urls import path

from . import api

urlpatterns = [
    path("p2p/info", api.p2p_info),
    path("p2p/blocks", api.p2p_blocks),
    path("p2p/block", api.p2p_block),
    path("p2p/tx", api.p2p_tx),
    path("chain", api.chain),
    path("chain/block/<int:height>", api.block),
    path("chain/account/<str:ref>", api.account),
    path("lookup", api.lookup),
    path("qr/<str:ref>", api.qr),
    path("wallet/new", api.wallet_new),
    path("wallet/login", api.wallet_login),
    path("wallet/logout", api.wallet_logout),
    path("wallet/me", api.wallet_me),
    path("wallet/send", api.wallet_send),
    path("wallet/export", api.wallet_export),
    path("admin/status", api.admin_status),
    path("admin/create", api.admin_create),
    path("admin/join", api.admin_join),
    path("admin/action", api.admin_action),
]
