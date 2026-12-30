"""The shop: money that adds up, stock that is explained, sales that are never counted twice, and who may do what.
And the rooms of the file server."""
import base64
import datetime
import io
import json
import uuid
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from apps.business.models import BusinessSettings, Customer, Expense
from apps.core.models import Module
from apps.core.modules import invalidate
from apps.files import parts
from apps.files.models import FilesSettings, Member
from apps.shop import figures, stock, till
from apps.shop.models import Category, Move, Order, Place, Product, Sale, ShopSettings, Supplier


class Base(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("files", "hotspot"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        U = get_user_model()
        self.boss = U.objects.create_superuser("boss", "", "Str0ng-pass!")
        self.awa, self.eve = U.objects.create_user("awa", password="x"), U.objects.create_user("eve", password="x")
        for u in (self.awa, self.eve):
            Member.objects.create(user=u)
        s = ShopSettings.get()
        s.cashiers = [self.awa.pk]
        s.save()
        self.shop = stock.main_place()
        self.rice, self.cola = self.product("Rice", 100, 80, 10), self.product("Cola", 35, 24, 20, code="6001234567892")

    def product(self, name, price, cost=0, qty=0, **kw):
        p = Product.objects.create(name=name, price=D(str(price)), cost=D(str(cost)), **kw)
        if qty:
            stock.adjust(p, self.shop, "start", qty)
        return p

    def sale(self, *lines, m="cash", user=None, **kw):
        L = [{"p": str(p.pk), "qty": q, **(x[0] if x else {})} for p, q, *x in lines]
        t = sum(D(str(x.get("price", p.price))) * D(str(q)) - D(str(x.get("disc", 0))) for (p, q, *_), x in zip(lines, L)) - D(str(kw.get("disc", 0)))
        return till.sell(user or self.awa, {"uid": str(uuid.uuid4()), "lines": L, "pays": [{"m": m, "amount": str(t)}], **kw})

    def post(self, what, d=None, **kw):
        return self.client.post(f"/files/shop/api/{what}/", json.dumps(d or {}), content_type="application/json", **kw)


class TillTests(Base):
    def setUp(self):
        super().setUp()
        self.sh = till.open_shift(self.awa, 200)

    def test_a_sale(self):
        s = self.sale((self.rice, 2), (self.cola, 3), given=400)
        self.assertEqual((s.total, s.profit, s.number), (D("305"), D("73"), "S-00001"))
        self.assertEqual((stock.on_hand(self.rice), stock.on_hand(self.cola)), (8, 17))
        self.assertEqual(till.drawer(self.sh)["expected"], D("505"))
        m = Move.objects.filter(product=self.rice).first()
        self.assertEqual((m.kind, m.qty, m.after, m.ref), ("sale", -2, 8, s.number))

    def test_sent_twice_sold_once(self):
        d = {"uid": "the-same-sale-1", "lines": [{"p": str(self.rice.pk), "qty": 1}], "pays": [{"m": "cash", "amount": "100"}]}
        self.assertEqual(till.sell(self.awa, d).pk, till.sell(self.awa, d).pk)
        self.assertEqual((Sale.objects.count(), stock.on_hand(self.rice)), (1, 9))

    def test_a_discount_is_spread_to_the_last_butut(self):
        a, b, c = (self.product(n, "3.33", 1, 9) for n in "abc")
        s = self.sale((a, 1), (b, 1), (c, 1), user=self.awa, disc="0.10")
        self.assertEqual(sum(x.total for x in s.lines.all()), s.total)
        self.assertEqual(s.total, D("9.89"))

    def test_what_a_cashier_may_not(self):
        for bad in ({"disc": 20}, {}):
            with self.assertRaisesMessage(stock.ShopError, "manager"):
                self.sale((self.rice, 1, {"price": 90} if not bad else {}), **bad)
        with self.assertRaisesMessage(stock.ShopError, "add up"):
            till.sell(self.awa, {"uid": "wrong-money", "lines": [{"p": str(self.rice.pk), "qty": 1}], "pays": [{"m": "cash", "amount": "1"}]})
        self.assertEqual((Sale.objects.count(), stock.on_hand(self.rice)), (0, 10))
        with self.assertRaisesMessage(stock.ShopError, "not a manager"):
            self.sale((self.rice, 1), disc=20, approve={"user": "eve", "password": "x"})
        s = self.sale((self.rice, 1), disc=20, approve={"user": "boss", "password": "Str0ng-pass!"})
        self.assertEqual((s.total, s.user), (80, self.awa))

    def test_guessing_a_managers_password_is_slowed(self):
        for _ in range(5):
            with self.assertRaises(stock.ShopError):
                self.sale((self.rice, 1), disc=20, approve={"user": "boss", "password": "no"})
        with self.assertRaisesMessage(stock.ShopError, "Too many"):
            self.sale((self.rice, 1), disc=20, approve={"user": "boss", "password": "Str0ng-pass!"})

    def test_a_sale_from_the_time_without_network(self):
        at = timezone.now() - datetime.timedelta(hours=2)
        s = self.sale((self.rice, 12, {"price": 95}), offline=True, at=at.isoformat())
        self.assertEqual((s.at, stock.on_hand(self.rice)), (at, -2))
        self.assertEqual(len(s.flags), 2, s.flags)
        self.assertIn("minus", [a["act"] for a in figures.advice(stock.shelf())])
        ShopSettings.objects.update(oversell=False)
        with self.assertRaisesMessage(stock.ShopError, "only 0 left"):
            self.sale((self.rice, 1))

    def test_vat_is_inside_the_price(self):
        b = BusinessSettings.get()
        b.vat_on, b.vat_rate = True, D("15")
        b.save()
        free = self.product("Book", 50, 10, 5, vat=False)
        s = self.sale((self.product("Soap", 115, 60, 5), 1), (free, 1))
        self.assertEqual((s.vat, s.total, s.profit), (15, 165, 80))

    def test_it_comes_back(self):
        s = self.sale((self.cola, 3), disc="0.05")
        ln = s.lines.get()
        till.open_shift(self.boss, 500)
        r1 = till.give_back(self.boss, s, {"lines": [{"line": ln.pk, "qty": 1, "shelf": True}]})
        r2 = till.give_back(self.boss, s, {"lines": [{"line": ln.pk, "qty": 2, "shelf": False}]})
        self.assertEqual(r1.total + r2.total, -s.total)
        self.assertEqual(stock.on_hand(self.cola), 18, "the two broken ones do not go back")
        self.assertEqual(s.profit + r1.profit + r2.profit, -48)
        with self.assertRaisesMessage(stock.ShopError, "only 0"):
            till.give_back(self.boss, s, {"lines": [{"line": ln.pk, "qty": 1}]})

    def test_pay_later(self):
        c = Customer.objects.create(name="Fatou")
        with self.assertRaisesMessage(stock.ShopError, "Who pays later"):
            self.sale((self.rice, 1), m="later")
        self.sale((self.rice, 2), m="later", customer=str(c.pk))
        self.assertEqual(till.owes(), {c.pk: 200})
        with self.assertRaises(stock.ShopError):
            till.pay_tab(self.awa, c, 201)
        till.pay_tab(self.awa, c, 150)
        self.assertEqual((till.owes(c)[c.pk], till.drawer(self.sh)["expected"]), (50, 350))
        today = timezone.localdate()
        self.assertEqual(figures.money_in(today, today), 150)

    def test_wifi_vouchers(self):
        from apps.billing.models import Sale as WifiSale
        from apps.business.services import month_figures
        from apps.hotspot.models import Plan, Voucher
        p = self.product("Wi-Fi day", 25, kind="wifi", plan=Plan.objects.create(name="Day", price=25))
        s = self.sale((p, 2), (self.rice, 1))
        codes = s.lines.get(kind="wifi").codes
        self.assertEqual(Voucher.objects.filter(code__in=codes, sold=True).count(), 2)
        self.assertEqual(WifiSale.objects.get().amount, 50)
        t = timezone.localdate()
        f = month_figures(t.year, t.month)
        self.assertEqual((f["wifi"], f["shop"], f["in"]), (50, 100, 150), "never counted twice")

    def test_the_drawer(self):
        self.sale((self.rice, 1))
        self.sale((self.rice, 1), m="wave")
        till.cash_move(self.sh, -50, "taxi")
        with self.assertRaises(stock.ShopError):
            till.cash_move(self.sh, -5000, "bank")
        sh = till.close_shift(self.sh, 240)
        self.assertEqual((sh.expected, sh.counted - sh.expected), (250, -10))
        with self.assertRaisesMessage(stock.ShopError, "Open your drawer"):
            self.sale((self.rice, 1))


class StockTests(Base):
    def test_an_order_and_the_average_cost(self):
        o = stock.save_order({"supplier": None, "lines": [{"p": str(self.rice.pk), "qty": 10, "cost": 100}]}, self.boss)
        self.assertEqual((o.total, stock.on_hand(self.rice)), (1000, 10))
        day = timezone.localdate() + datetime.timedelta(days=5)
        stock.receive(o, {"lines": [{"p": str(self.rice.pk), "qty": 30, "cost": 100, "expires": day.isoformat()}], "expense": True}, self.boss)
        self.rice.refresh_from_db()
        self.assertEqual((self.rice.cost, stock.on_hand(self.rice), self.rice.expires), (95, 40, day))
        self.assertEqual(Expense.objects.get().amount, 3000)
        with self.assertRaises(stock.ShopError):
            stock.receive(o, None, self.boss)

    def test_what_to_buy(self):
        s = Supplier.objects.create(name="B", days=2)
        Product.objects.update(created=timezone.now() - datetime.timedelta(days=60), supplier=s)
        Product.objects.filter(pk=self.cola.pk).update(pack=24)
        till.open_shift(self.boss, 0)
        self.sale((self.cola, 14), user=self.boss)                    # half a one a day over 28 days
        r = {x["p"].name: x for x in stock.shelf()}
        self.assertEqual((r["Cola"]["pace"], r["Cola"]["left"], r["Cola"]["due"]), (.5, 12, False))
        self.sale((self.cola, 5), user=self.boss)
        r = {x["p"].name: x for x in stock.shelf()}["Cola"]
        self.assertTrue(r["due"])
        self.assertEqual(r["buy"], 24, "whole cartons")
        stock.save_order({"lines": [{"p": str(self.cola.pk), "qty": 24, "cost": 24}]})
        self.assertFalse({x["p"].name: x for x in stock.shelf()}["Cola"]["due"], "it is on its way")

    def test_selling_goes_on_during_a_count(self):
        from apps.shop.models import Count
        c = Count.objects.create(place=self.shop)
        stock.count_put(c, self.rice, 8, self.boss)
        till.open_shift(self.awa, 0)
        self.sale((self.rice, 3))
        stock.count_put(c, self.cola, 5, self.boss)
        stock.count_put(c, self.cola, 15, self.boss, add=True)
        c = stock.count_finish(c, self.boss)
        self.assertEqual((stock.on_hand(self.rice), stock.on_hand(self.cola)), (5, 20))
        self.assertEqual((c.result["right"], [r["diff"] for r in c.result["rows"]]), (1, [-2]))

    def test_places_and_losses(self):
        b = Place.objects.create(name="Store", sells=False)
        stock.transfer(self.rice, self.shop, b, 4)
        with self.assertRaises(stock.ShopError):
            stock.transfer(self.rice, self.shop, b, 7)
        stock.adjust(self.rice, b, "loss", 1, "wet")
        self.assertEqual({x.place.name: x.qty for x in self.rice.levels.all()}, {"Shop": 6, "Store": 3})
        with self.assertRaises(stock.ShopError):
            till.open_shift(self.awa, 0, str(b.pk))

    def test_own_barcodes_are_real_ones(self):
        c = stock.new_code()
        self.assertEqual((len(c), sum(int(x) * (3 if i % 2 else 1) for i, x in enumerate(c)) % 10), (13, 0))


class PagesTests(Base):
    def test_who_sees_what(self):
        for user, till_, shop in ((self.eve, 403, 403), (self.awa, 200, 302), (self.boss, 200, 200)):
            self.client.force_login(user)
            self.assertEqual(self.client.get("/files/shop/till/").status_code, till_)
            self.assertEqual(self.client.get("/files/shop/").status_code, shop)
        self.client.force_login(self.awa)
        for w in ("today", "shelf", "sales", "money", "settings", "tabs", "orders", "counts"):
            self.assertEqual(self.client.get(f"/files/shop/api/{w}/").status_code, 403, w)
        for w in ("product", "stock", "order", "back", "settings", "list", "count"):
            self.assertEqual(self.post(w).status_code, 403, w)
        self.assertEqual(self.client.get("/files/shop/out/products.xlsx").status_code, 404)
        self.assertNotIn("cost", self.client.get("/files/shop/api/till/").json()["products"][0], "a cashier does not see what things cost")
        self.client.logout()
        self.assertEqual(self.post("sell").status_code, 302)

    def test_every_page_and_question(self):
        self.client.force_login(self.boss)
        self.post("shift", {"do": "open", "cash": 100})
        self.sale((self.rice, 1), user=self.boss)
        for t in ("", "products/", "orders/", "count/", "sales/", "tabs/", "money/", "settings/", "till/", "screen/"):
            self.assertEqual(self.client.get(f"/files/shop/{t}").status_code, 200, t)
        self.assertEqual(self.client.get("/files/shop/nothing/").status_code, 404)
        for w in ("till", "mine", "today", "shelf", "orders", "counts", "sales", "tabs", "money", "settings"):
            r = self.client.get(f"/files/shop/api/{w}/")
            self.assertEqual(r.status_code, 200, w)
        self.assertEqual(self.client.get("/files/shop/api/money/").json()["total"], 100)
        self.assertEqual(self.client.get("/files/shop/api/today/").json()["now"]["n"], 1)
        for w in ("products", "sales", "example"):
            self.assertEqual(self.client.get(f"/files/shop/out/{w}.xlsx").status_code, 200)
        for d in ({"p": "no-id"}, {"p": [1]}, {}):
            self.assertIn(self.post("stock", d).status_code, (400, 404))
        self.assertEqual(self.post("sell", {"uid": "abcdefghij", "lines": ["x"]}).status_code, 400)

    def test_a_product_with_a_picture(self):
        from PIL import Image
        self.client.force_login(self.boss)
        b = io.BytesIO()
        Image.new("RGB", (500, 300), "red").save(b, "PNG")
        d = {"name": "Mango", "price": "15", "cost": "9", "cat": "Fruit", "supplier": "Market", "stock": "30", "code": "", "photo": "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()}
        p = self.post("product", d).json()["product"]
        self.assertEqual((stock.on_hand(Product.objects.get(pk=p["id"])), Category.objects.get().name), (30, "Fruit"))
        self.assertEqual(self.client.get(p["photo"])["Content-Type"], "image/webp")
        self.assertEqual(self.post("product", {"name": "x", "price": 1, "photo": "data:image/png;base64,AAAA"}).status_code, 400)
        self.assertEqual(self.post("product", {"name": "x", "price": 1, "code": self.cola.code}).status_code, 400)

    def test_an_excel_list(self):
        from openpyxl import Workbook
        wb = Workbook()
        for r in (["Product", "Bar code!", "Selling Price", "Cost", "Qty", "Group"], ["Tea", None, 30, 20, 12, "Drinks"], ["Cola", 6001234567892, 40, 25, 99, "Drinks"], ["No price", None, None, None, None, None]):
            wb.active.append(r)
        b = io.BytesIO()
        wb.save(b)
        self.client.force_login(self.boss)
        r = self.client.post("/files/shop/bring/", {"file": SimpleUploadedFile("list.xlsx", b.getvalue())}).json()
        self.assertEqual((r["new"], r["known"], r["skippedN"]), (1, 1, 1), r)
        self.cola.refresh_from_db()
        self.assertEqual((self.cola.price, stock.on_hand(self.cola)), (40, 20), "the stock of what is known stays")
        r = self.client.post("/files/shop/bring/", {"file": SimpleUploadedFile("l.csv", b"name;price\nBread;10\n")}).json()
        self.assertEqual(r["new"], 1)

    def test_settings_never_touch_the_numbers(self):
        self.client.force_login(self.boss)
        stock.number("next_sale", "S-")
        self.assertEqual(self.post("settings", {"footer": "Bye", "people": [{"id": self.eve.pk, "cashier": True}]}).status_code, 200)
        s = ShopSettings.get()
        self.assertEqual((s.next_sale, s.footer, s.cashiers), (2, "Bye", [self.eve.pk]))

    def test_the_customers_receipt(self):
        till.open_shift(self.awa, 0)
        s = self.sale((self.rice, 1), note="secret note")
        r = self.client.get(f"/f/shop/{s.token}/")
        self.assertContains(r, "Rice")
        for no in ("secret note", "awa", "80.00"):
            self.assertNotContains(r, no)
        self.assertEqual(self.client.get("/f/shop/wrong/").status_code, 404)

    def test_the_evening_message(self):
        from apps.monitoring.models import Alert
        from apps.shop.tasks import evening
        Product.objects.filter(pk=self.rice.pk).update(reorder=10)
        self.assertEqual(evening(), 1)
        self.assertIn("Rice", Alert.objects.get(source="shop").message)
        parts.switch("shop", "off")
        self.assertEqual(evening(), 0)
        self.assertFalse(Order.objects.exists())


class RoomsTests(Base):
    def test_only_administrators_switch(self):
        self.client.force_login(self.eve)
        self.assertEqual(self.client.post("/files/rooms/", {"key": "planner", "state": "off"}).status_code, 403)
        self.assertEqual(parts.states()["planner"], "on")
        self.client.force_login(self.boss)
        self.assertContains(self.client.get("/files/rooms/"), "rm-w", count=len(parts.PARTS))
        self.assertEqual(self.client.post("/files/rooms/", {"key": "drives", "state": "off"}).status_code, 400)
        self.assertEqual(self.client.post("/files/rooms/", {"key": "planner", "state": "off"}).json()["states"]["planner"], "off")

    def test_off_is_off_for_everybody_and_back_again(self):
        self.client.force_login(self.boss)
        for p in parts.PARTS:
            url = p["urls"][0]
            if p["key"] in ("studio",):
                continue
            parts.switch(p["key"], "off")
            r = self.client.get(url)
            self.assertEqual(r.status_code, 404, p["key"])
            self.assertNotContains(self.client.get("/files/"), f'<a href="{url}"')
            if not p.get("needs"):
                self.assertContains(r, "Switch it on", status_code=404)
            parts.switch(p["key"], "on")
            self.assertEqual(self.client.get(url).status_code, 200, p["key"])

    def test_admins_only(self):
        parts.switch("planner", "admins")
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get("/files/planner/").status_code, 200)
        self.client.force_login(self.eve)
        r = self.client.get("/files/planner/")
        self.assertContains(r, "Ask an administrator", status_code=404)

    def test_public_links_and_programs(self):
        till.open_shift(self.awa, 0)
        s = self.sale((self.rice, 1))
        parts.switch("shop", "off")
        self.assertEqual(self.client.get(f"/f/shop/{s.token}/").status_code, 404)
        self.client.force_login(self.awa)
        self.assertEqual(self.client.get("/files/shop/api/till/").json()["part"], "shop")
        parts.switch("office", "off")
        self.client.force_login(self.boss)
        self.assertContains(self.client.get("/files/office/studio/"), "It needs Office", status_code=404)

    def test_chat_has_one_switch_and_not_two(self):
        parts.switch("chat", "off")
        self.assertFalse(FilesSettings.get().chat_enabled)
        self.client.force_login(self.boss)
        self.client.post("/api/v1/files/admin/settings", json.dumps({"chat_enabled": True}), content_type="application/json")
        self.assertEqual(parts.states()["chat"], "on")
