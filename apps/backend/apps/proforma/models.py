import secrets

from django.conf import settings
from django.db import models


def generate_proforma_number() -> str:
    return f"PF-{secrets.randbelow(10**8):08d}"


PROFORMA_STATUS_CHOICES = [
    ("DRAFT", "پیش‌نویس"),
    ("CONVERTED", "تبدیل به سفارش شد"),
]


class ProformaInvoice(models.Model):
    """درخواست مدیر — پیش‌فاکتور برای مشتری‌های شرکتی: مشخصات شرکت و محصول
    ثبت می‌شود تا فقط PDF برایشان فرستاده شود، بدون این‌که سفارش واقعی ساخته
    شود (موجودی رزرو نمی‌شود). اگر مشتری پذیرفت، با «تبدیل به سفارش» همین
    پیش‌فاکتور یک Order واقعی می‌سازد (admin_create_order، فاکتور نوع حقوقی)."""

    number = models.CharField(max_length=20, unique=True, default=generate_proforma_number, editable=False)
    company_name = models.CharField(max_length=200)
    company_national_id = models.CharField(max_length=11, blank=True)
    company_economic_code = models.CharField(max_length=30, blank=True)
    company_registration_number = models.CharField(max_length=30, blank=True)
    contact_name = models.CharField(max_length=100, blank=True)
    contact_phone = models.CharField(max_length=20, blank=True)
    contact_address = models.TextField(blank=True)
    note = models.TextField(blank=True)
    valid_until = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=10, choices=PROFORMA_STATUS_CHOICES, default="DRAFT")
    converted_order = models.ForeignKey(
        "orders.Order", on_delete=models.SET_NULL, blank=True, null=True, related_name="source_proforma"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.number} — {self.company_name}"

    @property
    def subtotal(self) -> int:
        return sum(item.final_price for item in self.items.all())


class ProformaInvoiceItem(models.Model):
    proforma = models.ForeignKey(ProformaInvoice, on_delete=models.CASCADE, related_name="items")
    # عمداً nullable — پیش‌فاکتور می‌تواند یک قلم کاملاً آزاد/بدون محصول
    # کاتالوگ داشته باشد (فقط برای نمایش قیمت در PDF)؛ اما چنین قلمی موقع
    # «تبدیل به سفارش» قابل تبدیل نیست (admin_create_order به واریانت نیاز دارد).
    variant = models.ForeignKey(
        "catalog.ProductVariant", on_delete=models.SET_NULL, blank=True, null=True, related_name="+"
    )
    product_name = models.CharField(max_length=200)
    sku = models.CharField(max_length=50, blank=True)
    unit_price = models.PositiveIntegerField()
    quantity = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"{self.product_name} x{self.quantity}"

    @property
    def final_price(self) -> int:
        return self.unit_price * self.quantity
