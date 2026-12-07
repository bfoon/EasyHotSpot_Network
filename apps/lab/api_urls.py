from django.urls import path

from . import api

urlpatterns = [
    path("hello/", api.hello),
    path("start/", api.start),
    path("vouchers/", api.vouchers),
    path("observe/", api.observe),
    path("finish/", api.finish),
    path("cleanup/", api.cleanup),
]
