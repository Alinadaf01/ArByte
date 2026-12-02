from django.conf import settings
from django.db import models

COST_CURRENCY_CHOICES = [
    ("USD", "دلاری (خرید از دبی)"),
    ("TOMAN", "تومانی (خرید داخلی/همکار)"),
]

WALLET_TRANSACTION_TYPES = [
    ("BUY", "خرید دلار"),
    ("SPEND", "مصرف دلار"),
    ("ADJUST", "اصلاح دستی"),
]


class OrderItemCost(models.Model):
    """درخواست مدیر — بهای تمام‌شده‌ی هر قلم فروخته‌شده، برای سود دقیق:
    بعضی کالاها دلاری از دبی خریداری می‌شوند (هزینه/ارسال/سود دلاری روی
    آن حساب می‌شود)، بعضی از همکار داخلی تومانی. سود نهایی همیشه تومانی
    گزارش می‌شود — پولی که واقعاً در حساب تومانی می‌نشیند — حتی وقتی بهای
    تمام‌شده دلاری بوده (با همان نرخ تبدیل لحظه‌ی خرید)."""

    order_item = models.OneToOneField("orders.OrderItem", on_delete=models.CASCADE, related_name="cost")
    currency = models.CharField(max_length=5, choices=COST_CURRENCY_CHOICES)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    shipping_cost_usd = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True, default=0)
    fx_rate_toman = models.PositiveIntegerField(blank=True, null=True, help_text="نرخ تبدیل لحظه‌ی خرید همین کالا")
    cost_toman = models.PositiveIntegerField(blank=True, null=True)
    supplier_note = models.CharField(max_length=200, blank=True, help_text="مثلاً «دبی» یا نام همکار داخلی")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"هزینه‌ی {self.order_item_id} — {self.total_cost_toman:,} تومان"

    @property
    def total_cost_toman(self) -> int:
        if self.currency == "USD":
            usd_total = (self.cost_usd or 0) + (self.shipping_cost_usd or 0)
            return round(usd_total * (self.fx_rate_toman or 0))
        return self.cost_toman or 0

    @property
    def profit_toman(self) -> int:
        return self.order_item.final_price - self.total_cost_toman


class UsdWalletTransaction(models.Model):
    """درخواست مدیر — رفع سردرگمی باقی‌مانده‌ی دلاری: جنسی ۳۷۰ دلاری فروخته
    می‌شود ولی باید ۴۰۰ دلار خرید (دلار خرد در ایران خرید‌و‌فروش نمی‌شود)؛
    ۳۰ دلار مازاد به‌جای گم‌شدن در محاسبات هر سفارش، همین‌جا موجودیِ کیف
    دلاری می‌ماند و برای خرید بعدی مصرف می‌شود — یک دفترِ ساده‌ی ورود/خروج
    دلار، کاملاً دستی و جدا از OrderItemCost (که فقط بهای تمام‌شده‌ی یک
    قلم فروخته‌شده را ثبت می‌کند، نه جریان نقدی دلاری را)."""

    type = models.CharField(max_length=10, choices=WALLET_TRANSACTION_TYPES)
    # همیشه اثر واقعی روی موجودی (مثبت=افزایش، منفی=کاهش) — نه یک مقدار مطلق
    # که جهتش را از type حدس بزنیم؛ ADJUST هم می‌تواند منفی باشد.
    delta_usd = models.DecimalField(max_digits=10, decimal_places=2)
    amount_toman = models.PositiveIntegerField(blank=True, null=True, help_text="فقط BUY — تومان پرداخت‌شده")
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_type_display()}: {self.delta_usd:+}"
