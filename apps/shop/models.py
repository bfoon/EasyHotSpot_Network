"""The shop: products, what is on the shelves, the till, orders to suppliers, counts, and who owes what.

Stock is never typed over: every change is one line in Move (a sale, a delivery, a count, a loss…), and Level is their sum
for each product and place. Money and quantities are Decimal."""
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.business.models import MONEY
from apps.core.models import BaseModel, SingletonModel

QTY = {"max_digits": 12, "decimal_places": 3, "default": Decimal("0")}
USER = {"to": settings.AUTH_USER_MODEL, "null": True, "blank": True, "on_delete": models.SET_NULL, "related_name": "+"}
METHODS = [("cash", "Cash"), ("wave", "Wave"), ("qmoney", "QMoney"), ("afrimoney", "Afrimoney"), ("card", "Card"), ("bank", "Bank transfer"), ("later", "Pay later")]


def token():
    return secrets.token_urlsafe(12)


class ShopSettings(SingletonModel):
    name = models.CharField(max_length=80, blank=True)
    footer = models.CharField(max_length=160, blank=True, default="Thank you, come again!")
    paper = models.PositiveSmallIntegerField(default=80)                       # mm
    methods = models.JSONField(default=list, blank=True)                       # the ones offered; empty: all
    pay_to = models.CharField(max_length=120, blank=True)                      # "Wave 300 1234", on the customer's screen
    oversell = models.BooleanField(default=True)
    cashier_discount = models.PositiveSmallIntegerField(default=5)             # percent, without a manager
    cover_days = models.PositiveSmallIntegerField(default=14)
    evening = models.BooleanField(default=True)
    managers = models.JSONField(default=list, blank=True)
    cashiers = models.JSONField(default=list, blank=True)
    next_sale = models.PositiveIntegerField(default=1)
    next_order = models.PositiveIntegerField(default=1)
    next_code = models.PositiveIntegerField(default=1)


class Place(BaseModel):
    name = models.CharField(max_length=60, unique=True)
    sells = models.BooleanField(default=True)                                  # has a till; else a store room

    class Meta:
        ordering = ["created"]


class Category(BaseModel):
    name = models.CharField(max_length=60, unique=True)
    color = models.CharField(max_length=7, default="#0f766e")

    class Meta:
        ordering = ["name"]


class Supplier(BaseModel):
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=40, blank=True)
    note = models.CharField(max_length=200, blank=True)
    days = models.PositiveSmallIntegerField(default=3)                         # from the order to the delivery

    class Meta:
        ordering = ["name"]


class Product(BaseModel):
    KINDS = [("goods", "Goods with stock"), ("service", "Service, no stock"), ("wifi", "Wi-Fi voucher")]
    name = models.CharField(max_length=120, db_index=True)
    code = models.CharField(max_length=40, blank=True, db_index=True)          # the barcode
    kind = models.CharField(max_length=8, choices=KINDS, default="goods")
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="products")
    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="products")
    plan = models.ForeignKey("hotspot.Plan", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    unit = models.CharField(max_length=12, default="piece")
    price = models.DecimalField(**MONEY)
    cost = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0"))    # the average of what it cost
    pack = models.DecimalField(max_digits=9, decimal_places=3, default=Decimal("1"))     # pieces in a carton, for orders
    reorder = models.DecimalField(**QTY)
    expires = models.DateField(null=True, blank=True)
    vat = models.BooleanField(default=True)
    icon = models.CharField(max_length=8, blank=True)
    photo = models.BinaryField(null=True, blank=True)
    photo_at = models.PositiveIntegerField(default=0)
    star = models.BooleanField(default=False)
    active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Level(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="levels")
    place = models.ForeignKey(Place, on_delete=models.CASCADE, related_name="levels")
    qty = models.DecimalField(**QTY)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["product", "place"], name="shop_level_once")]


class Move(models.Model):
    KINDS = [("start", "First count"), ("in", "Delivery"), ("sale", "Sold"), ("return", "Came back"), ("count", "Counted"), ("loss", "Lost or broken"),
             ("use", "Used in the shop"), ("move", "Moved")]
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="moves")
    place = models.ForeignKey(Place, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=8, choices=KINDS)
    qty = models.DecimalField(**QTY)
    after = models.DecimalField(**QTY)
    cost = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0"))
    ref = models.CharField(max_length=80, blank=True)
    by = models.ForeignKey(**USER)
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-at", "-pk"]


class Shift(BaseModel):
    """A drawer in somebody's hands: from the float to the count."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="+")
    float = models.DecimalField(**MONEY)
    cash = models.JSONField(default=list, blank=True)                          # [{amount, why, at}]: in and out of the drawer
    closed = models.DateTimeField(null=True, blank=True, db_index=True)
    counted = models.DecimalField(null=True, blank=True, max_digits=14, decimal_places=2)
    expected = models.DecimalField(null=True, blank=True, max_digits=14, decimal_places=2)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created"]


class Sale(BaseModel):
    """One receipt. A return is a sale with minus signs, so every sum is right without looking at the kind."""
    uid = models.CharField(max_length=40, unique=True)                         # made by the till: sent twice, sold once
    number = models.CharField(max_length=20, db_index=True)
    token = models.CharField(max_length=24, unique=True, default=token)
    of = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="returns")
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="+")
    user = models.ForeignKey(**USER)
    customer = models.ForeignKey("business.Customer", null=True, blank=True, on_delete=models.SET_NULL, related_name="shop_sales")
    at = models.DateTimeField(db_index=True)
    discount = models.DecimalField(**MONEY)
    vat = models.DecimalField(**MONEY)
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    total = models.DecimalField(**MONEY)
    profit = models.DecimalField(**MONEY)
    pays = models.JSONField(default=list)                                      # [{m, amount, ref}]
    later = models.DecimalField(**MONEY)                                       # the part of it on "pay later"
    given = models.DecimalField(**MONEY)                                       # cash handed over
    note = models.CharField(max_length=200, blank=True)
    flags = models.JSONField(default=list, blank=True)                         # what the owner should look at

    class Meta:
        ordering = ["-at", "-created"]


class SaleLine(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, null=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=8, default="goods")
    name = models.CharField(max_length=120)
    unit = models.CharField(max_length=12, blank=True)
    qty = models.DecimalField(**QTY)
    price = models.DecimalField(**MONEY)
    discount = models.DecimalField(**MONEY)
    total = models.DecimalField(**MONEY)                                       # what was paid for it, all discounts off
    cost = models.DecimalField(**MONEY)
    codes = models.JSONField(default=list, blank=True)                         # Wi-Fi codes

    class Meta:
        ordering = ["pk"]


class TabPayment(BaseModel):
    """Money for what was bought on "pay later"."""
    customer = models.ForeignKey("business.Customer", on_delete=models.PROTECT, related_name="shop_payments")
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.PROTECT, related_name="tabs")
    amount = models.DecimalField(**MONEY)
    method = models.CharField(max_length=10, choices=METHODS[:-1], default="cash")
    user = models.ForeignKey(**USER)

    class Meta:
        ordering = ["-created"]


class Order(BaseModel):
    """To a supplier. Received, it puts the goods on the shelf and sets the new average cost."""
    STATUS = [("ordered", "On its way"), ("received", "Received"), ("cancelled", "Cancelled")]
    number = models.CharField(max_length=20)
    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="orders")
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, choices=STATUS, default="ordered", db_index=True)
    lines = models.JSONField(default=list)                                     # [{p, name, qty, cost, expires}]
    total = models.DecimalField(**MONEY)
    received = models.DateTimeField(null=True, blank=True)
    user = models.ForeignKey(**USER)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created"]


class Count(BaseModel):
    """A stock count: people type what they see; what the box thought is shown only when it is finished."""
    place = models.ForeignKey(Place, on_delete=models.CASCADE, related_name="+")
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    seen = models.JSONField(default=dict)                                      # {product: {qty, was, by, at}}
    done = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(default=dict, blank=True)
    user = models.ForeignKey(**USER)

    class Meta:
        ordering = ["-created"]
