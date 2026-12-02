from django.urls import reverse
from rest_framework.test import APITestCase

from apps.orders.models import Order
from apps.orders.testing import enable_payments
from apps.proforma.models import ProformaInvoice

from .base import AdminApiTestMixin


class AdminProformaTests(AdminApiTestMixin, APITestCase):
    """درخواست مدیر — پیش‌فاکتور برای مشتری شرکتی: فقط PDF، سفارش واقعی
    ساخته نمی‌شود، مگر با «تبدیل به سفارش»."""

    def setUp(self):
        enable_payments()
        self.client.force_authenticate(user=self.make_staff())
        self.product = self.make_product(stock=5, price=91_900_000)
        self.variant = self.product.variants.first()

    def _create(self, **overrides):
        payload = {
            "company_name": "شرکت نمونه پردازش",
            "company_national_id": "10101010101",
            "company_economic_code": "411111111111",
            "contact_name": "آقای مدیری",
            "contact_phone": "02112345678",
            "items": [{"variant_id": self.variant.pk, "unit_price": 91_900_000, "quantity": 2}],
        }
        payload.update(overrides)
        return self.client.post(reverse("admin-proforma-list"), payload, format="json")

    def test_create_proforma_does_not_create_order(self):
        response = self._create()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["status"], "DRAFT")
        self.assertEqual(response.data["subtotal"], 183_800_000)
        self.assertEqual(Order.objects.count(), 0)
        self.assertTrue(response.data["number"].startswith("PF-"))

    def test_missing_company_name_rejected(self):
        response = self._create(company_name="")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ProformaInvoice.objects.count(), 0)

    def test_free_text_item_without_variant_allowed_in_draft(self):
        response = self._create(
            items=[{"product_name": "لپ‌تاپ سفارشی (بدون کد کاتالوگ)", "unit_price": 100_000_000, "quantity": 1}]
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data["items"][0]["variant"])

    def test_pdf_download(self):
        create_response = self._create()
        response = self.client.get(reverse("admin-proforma-pdf", args=[create_response.data["id"]]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

    def _convert(self, proforma_id, **overrides):
        payload = {
            "mobile": "09121110000",
            "recipient_name": "شرکت نمونه پردازش",
            "shipping_province": "تهران",
            "shipping_city": "تهران",
            "shipping_address_line": "خیابان کریمخان",
        }
        payload.update(overrides)
        return self.client.post(reverse("admin-proforma-convert", args=[proforma_id]), payload, format="json")

    def test_convert_to_order_creates_corporate_order(self):
        create_response = self._create()
        proforma_id = create_response.data["id"]
        response = self._convert(proforma_id)
        self.assertEqual(response.status_code, 201, response.data)

        order = Order.objects.get(pk=response.data["orderId"])
        self.assertEqual(order.invoice_type, "CORPORATE")
        self.assertEqual(order.company_name, "شرکت نمونه پردازش")
        self.assertEqual(order.national_id, "10101010101")
        self.assertEqual(order.subtotal, 183_800_000)
        self.assertEqual(order.items.first().quantity, 2)

        proforma = ProformaInvoice.objects.get(pk=proforma_id)
        self.assertEqual(proforma.status, "CONVERTED")
        self.assertEqual(proforma.converted_order_id, order.pk)

    def test_convert_rejected_when_item_has_no_variant(self):
        create_response = self._create(
            items=[{"product_name": "کالای بدون کد کاتالوگ", "unit_price": 1_000_000, "quantity": 1}]
        )
        response = self._convert(create_response.data["id"])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)

    def test_convert_rejected_when_already_converted(self):
        create_response = self._create()
        proforma_id = create_response.data["id"]
        first = self._convert(proforma_id)
        self.assertEqual(first.status_code, 201)
        second = self._convert(proforma_id)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(Order.objects.count(), 1)

    def test_converted_proforma_cannot_be_edited_or_deleted(self):
        create_response = self._create()
        proforma_id = create_response.data["id"]
        self._convert(proforma_id)

        update_response = self.client.patch(
            reverse("admin-proforma-detail", args=[proforma_id]), {"company_name": "تغییر"}, format="json"
        )
        self.assertEqual(update_response.status_code, 400)

        delete_response = self.client.delete(reverse("admin-proforma-detail", args=[proforma_id]))
        self.assertEqual(delete_response.status_code, 400)
        self.assertEqual(ProformaInvoice.objects.count(), 1)

    def test_update_draft_items(self):
        create_response = self._create()
        proforma_id = create_response.data["id"]
        response = self.client.patch(
            reverse("admin-proforma-detail", args=[proforma_id]),
            {"items": [{"variant_id": self.variant.pk, "unit_price": 91_900_000, "quantity": 5}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["subtotal"], 459_500_000)

    def test_list_and_search(self):
        self._create()
        response = self.client.get(reverse("admin-proforma-list"), {"search": "نمونه پردازش"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
