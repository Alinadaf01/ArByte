from django.urls import reverse
from rest_framework.test import APITestCase

from apps.orders.models import Order
from apps.orders.testing import enable_payments

from .base import AdminApiTestMixin


class AdminOrderItemCostTests(AdminApiTestMixin, APITestCase):
    """درخواست مدیر — بهای تمام‌شده‌ی هر قلم برای سود دقیق: کالای دلاری
    (دبی) با نرخ تبدیل، یا کالای تومانی (همکار داخلی)."""

    def setUp(self):
        enable_payments()
        self.client.force_authenticate(user=self.make_staff())
        self.product = self.make_product(stock=3, price=150_000_000)
        self.variant = self.product.variants.first()
        response = self.client.post(
            reverse("admin-order-manual-create"),
            {
                "mobile": "09121110011",
                "recipient_name": "مشتری تست",
                "shipping_province": "تهران",
                "shipping_city": "تهران",
                "shipping_address_line": "خیابان آزادی",
                "items": [{"variant_id": self.variant.pk, "quantity": 1}],
                "payment_plan": "BANK_TRANSFER",
                "mark_paid": True,
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        self.order = Order.objects.get(order_number=response.data["order_number"])
        self.item_id = response.data["items"][0]["id"]

    def _set_cost(self, **overrides):
        payload = {"currency": "USD", "cost_usd": "900", "fx_rate_toman": 150_000, "shipping_cost_usd": "20"}
        payload.update(overrides)
        return self.client.post(
            reverse("admin-order-item-cost", args=[self.order.pk, self.item_id]), payload, format="json"
        )

    def test_set_usd_cost_computes_profit(self):
        response = self._set_cost()
        self.assertEqual(response.status_code, 200, response.data)
        item = response.data["items"][0]
        # (900 + 20) × 150,000 = 138,000,000 — فروش 150,000,000 → سود 12,000,000
        self.assertEqual(item["cost"]["total_cost_toman"], 138_000_000)
        self.assertEqual(item["cost"]["profit_toman"], 12_000_000)

    def test_set_toman_cost_computes_profit(self):
        response = self._set_cost(currency="TOMAN", cost_toman=100_000_000, cost_usd=None, fx_rate_toman=None)
        self.assertEqual(response.status_code, 200, response.data)
        item = response.data["items"][0]
        self.assertEqual(item["cost"]["total_cost_toman"], 100_000_000)
        self.assertEqual(item["cost"]["profit_toman"], 50_000_000)

    def test_usd_cost_requires_fx_rate(self):
        response = self._set_cost(fx_rate_toman=None)
        self.assertEqual(response.status_code, 400)

    def test_toman_cost_requires_positive_amount(self):
        response = self._set_cost(currency="TOMAN", cost_toman=0, cost_usd=None, fx_rate_toman=None)
        self.assertEqual(response.status_code, 400)

    def test_updating_cost_overwrites_previous(self):
        self._set_cost()
        response = self._set_cost(currency="TOMAN", cost_toman=90_000_000, cost_usd=None, fx_rate_toman=None)
        self.assertEqual(response.status_code, 200, response.data)
        item = response.data["items"][0]
        self.assertEqual(item["cost"]["currency"], "TOMAN")
        self.assertEqual(item["cost"]["total_cost_toman"], 90_000_000)
        self.assertIsNone(item["cost"]["cost_usd"])


class AdminUsdWalletTests(AdminApiTestMixin, APITestCase):
    """درخواست مدیر — رفع سردرگمی باقی‌مانده‌ی دلاری (دلار خرد قابل خرید
    نیست): ۴۰۰ دلار خریداری، ۳۷۰ دلار مصرف شده برای یک سفارش، ۳۰ دلار باقی
    می‌ماند — نه گم می‌شود نه باعث سردرگمی در حساب‌ها."""

    def setUp(self):
        self.client.force_authenticate(user=self.make_staff())

    def test_buy_then_spend_leaves_correct_balance(self):
        buy = self.client.post(
            reverse("admin-accounting-wallet"),
            {"action": "buy", "amount_usd": "400", "amount_toman": 60_000_000, "note": "خرید از صرافی"},
            format="json",
        )
        self.assertEqual(buy.status_code, 200, buy.data)
        self.assertEqual(buy.data["balanceUsd"], "400.00")

        spend = self.client.post(
            reverse("admin-accounting-wallet"),
            {"action": "spend", "amount_usd": "370", "note": "پرداخت به تأمین‌کننده‌ی دبی"},
            format="json",
        )
        self.assertEqual(spend.status_code, 200, spend.data)
        self.assertEqual(spend.data["balanceUsd"], "30.00")
        self.assertEqual(len(spend.data["transactions"]), 2)

    def test_adjustment_requires_note(self):
        response = self.client.post(
            reverse("admin-accounting-wallet"), {"action": "adjust", "delta_usd": "5", "note": ""}, format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_negative_adjustment_reduces_balance(self):
        self.client.post(
            reverse("admin-accounting-wallet"),
            {"action": "buy", "amount_usd": "100", "amount_toman": 15_000_000},
            format="json",
        )
        response = self.client.post(
            reverse("admin-accounting-wallet"),
            {"action": "adjust", "delta_usd": "-10", "note": "اصلاح اشتباه ثبت قبلی"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["balanceUsd"], "90.00")

    def test_empty_wallet_balance_is_zero(self):
        response = self.client.get(reverse("admin-accounting-wallet"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["balanceUsd"], "0")


class AdminMonthlyProfitReportTests(AdminApiTestMixin, APITestCase):
    def setUp(self):
        enable_payments()
        self.staff = self.make_staff()
        self.client.force_authenticate(user=self.staff)

    def _paid_order_with_cost(self, *, price, cost_toman):
        product = self.make_product(sku=f"ACC-{price}", slug=f"acc-{price}", stock=2, price=price)
        variant = product.variants.first()
        response = self.client.post(
            reverse("admin-order-manual-create"),
            {
                "mobile": "09121110022",
                "recipient_name": "مشتری تست",
                "shipping_province": "تهران",
                "shipping_city": "تهران",
                "shipping_address_line": "خیابان آزادی",
                "items": [{"variant_id": variant.pk, "quantity": 1}],
                "payment_plan": "BANK_TRANSFER",
                "mark_paid": True,
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        order_id = response.data["id"]
        item_id = response.data["items"][0]["id"]
        self.client.post(
            reverse("admin-order-item-cost", args=[order_id, item_id]),
            {"currency": "TOMAN", "cost_toman": cost_toman},
            format="json",
        )
        return order_id

    def test_report_aggregates_current_month_profit(self):
        self._paid_order_with_cost(price=100_000_000, cost_toman=70_000_000)
        self._paid_order_with_cost(price=50_000_000, cost_toman=40_000_000)

        response = self.client.get(reverse("admin-accounting-monthly-report"))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data["months"]), 1)
        month = response.data["months"][0]
        self.assertEqual(month["revenueToman"], 150_000_000)
        self.assertEqual(month["costToman"], 110_000_000)
        self.assertEqual(month["profitToman"], 40_000_000)
        self.assertEqual(month["orderCount"], 2)

    def test_items_without_cost_excluded_from_report(self):
        product = self.make_product(sku="ACC-NOCOST", slug="acc-nocost", stock=1, price=10_000_000)
        variant = product.variants.first()
        self.client.post(
            reverse("admin-order-manual-create"),
            {
                "mobile": "09121110033",
                "recipient_name": "مشتری تست",
                "shipping_province": "تهران",
                "shipping_city": "تهران",
                "shipping_address_line": "خیابان آزادی",
                "items": [{"variant_id": variant.pk, "quantity": 1}],
                "payment_plan": "BANK_TRANSFER",
                "mark_paid": True,
            },
            format="json",
        )
        response = self.client.get(reverse("admin-accounting-monthly-report"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["months"], [])
