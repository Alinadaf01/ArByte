from django.urls import reverse
from rest_framework.test import APITestCase

from apps.orders.models import Order

from .base import AdminApiTestMixin


class AdminUsdPresaleOrderTests(AdminApiTestMixin, APITestCase):
    """درخواست مدیر — پیش‌فروش دلاری: قیمت لپ‌تاپ آکبند با مشتری دلاری بسته
    شده (مثال خود مدیر: ۳۰۰۰ دلار، نصفه‌ی اول ۱۵۰۰ دلار با نرخ ۲۹۵٬۰۰۰، نصفه‌ی
    دوم بعداً با نرخ ۲۹۷٬۰۰۰ که لپ‌تاپ می‌رسد)."""

    def setUp(self):
        self.client.force_authenticate(user=self.make_staff())
        self.product = self.make_product(stock=3, price=91_900_000)
        self.variant = self.product.variants.first()

    def _create(self, **overrides):
        payload = {
            "mobile": "09121234567",
            "recipient_name": "مشتری پیش‌فروش",
            "shipping_province": "تهران",
            "shipping_city": "تهران",
            "shipping_address_line": "خیابان آزادی",
            "variant_id": self.variant.pk,
            "price_usd": "3000",
            "initial_payment_usd": "1500",
            "initial_fx_rate_toman": 295_000,
        }
        payload.update(overrides)
        return self.client.post(reverse("admin-order-usd-presale-create"), payload, format="json")

    def test_creates_usd_presale_order_paid_with_first_installment(self):
        response = self._create()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["status"], "PAID")
        self.assertEqual(response.data["payment_status"], "PARTIALLY_PAID")
        self.assertEqual(response.data["price_usd"], "3000.00")
        self.assertEqual(response.data["usd_paid_total"], "1500.00")
        self.assertEqual(response.data["usd_outstanding"], "1500.00")
        self.assertFalse(response.data["usd_settled"])
        # ۱۵۰۰ × ۲۹۵٬۰۰۰ = ۴۴۲٬۵۰۰٬۰۰۰ تومان
        self.assertEqual(response.data["final_total"], 442_500_000)
        self.assertEqual(response.data["subtotal"], 442_500_000)

        order = Order.objects.get(order_number=response.data["order_number"])
        self.assertEqual(order.items.first().final_price, 442_500_000)

    def test_second_installment_updates_total_and_settles(self):
        create_response = self._create()
        order_id = create_response.data["id"]

        response = self.client.post(
            reverse("admin-order-usd-payment-create", args=[order_id]),
            {"amount_usd": "1500", "fx_rate_toman": 297_000, "note": "تسویه بعد از رسیدن بار"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["usd_settled"])
        self.assertEqual(response.data["usd_paid_total"], "3000.00")
        self.assertEqual(response.data["usd_outstanding"], "0.00")
        self.assertEqual(response.data["payment_status"], "CONFIRMED")
        # ۴۴۲٬۵۰۰٬۰۰۰ + (۱۵۰۰ × ۲۹۷٬۰۰۰ = ۴۴۵٬۵۰۰٬۰۰۰) = ۸۸۸٬۰۰۰٬۰۰۰
        self.assertEqual(response.data["final_total"], 888_000_000)
        self.assertEqual(len(response.data["usd_payments"]), 2)

        order = Order.objects.get(pk=order_id)
        self.assertEqual(order.items.first().final_price, 888_000_000)

    def test_initial_payment_cannot_exceed_total_price(self):
        response = self._create(initial_payment_usd="3500")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)

    def test_second_installment_cannot_exceed_total_price(self):
        create_response = self._create()
        order_id = create_response.data["id"]
        response = self.client.post(
            reverse("admin-order-usd-payment-create", args=[order_id]),
            {"amount_usd": "2000", "fx_rate_toman": 297_000},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        order = Order.objects.get(pk=order_id)
        self.assertEqual(order.final_total, 442_500_000)

    def test_usd_payment_rejected_on_non_usd_order(self):
        regular_order = Order.objects.create(
            user=self.make_customer(), shipping_recipient_name="مشتری", shipping_mobile="09120000000",
            shipping_province="تهران", shipping_city="تهران", shipping_address_line="...",
            subtotal=100000, final_total=100000, status="PAID",
        )
        response = self.client.post(
            reverse("admin-order-usd-payment-create", args=[regular_order.pk]),
            {"amount_usd": "100", "fx_rate_toman": 295_000},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_invalid_mobile_rejected(self):
        response = self._create(mobile="123")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)

    def test_invoice_pdf_renders_usd_breakdown(self):
        create_response = self._create()
        order_id = create_response.data["id"]
        response = self.client.get(reverse("admin-order-invoice-pdf", args=[order_id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
