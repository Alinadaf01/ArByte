import os
import secrets
import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import Q
from django.db.models.functions import Upper


class Cart(models.Model):
    """Guest carts (session_key set, user null) merge into the user's cart on login."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=True, null=True, related_name="carts"
    )
    session_key = models.CharField(max_length=40, blank=True)
    # E-02 §۳ — انتخاب کوپن/روش ارسال روی خودِ سبد نگه داشته می‌شود (نه فقط
    # پارامتر لحظه‌ی ثبت سفارش) تا کاربر آن‌ها را روی صفحه‌ی /cart انتخاب کند
    # و در /checkout همان انتخاب اثر کند. اعتبارسنجی همیشه دوباره و زنده در
    # to_cart_response()/checkout() انجام می‌شود — نگه‌داشتن یک FK نامعتبر
    # (کوپن منقضی‌شده، روش غیرفعال‌شده) هرگز به‌تنهایی چیزی تأیید نمی‌کند.
    coupon = models.ForeignKey(
        "content.Coupon", on_delete=models.SET_NULL, blank=True, null=True, related_name="cart_applications"
    )
    shipping_method = models.ForeignKey(
        "settings.ShippingMethod", on_delete=models.SET_NULL, blank=True, null=True, related_name="carts"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user"], condition=models.Q(user__isnull=False), name="one_cart_per_user"),
            models.UniqueConstraint(
                fields=["session_key"],
                condition=models.Q(user__isnull=True) & ~models.Q(session_key=""),
                name="one_cart_per_guest_session",
            ),
        ]

    def __str__(self):
        return f"Cart({self.user or self.session_key})"


class CartItem(models.Model):
    """D-02 §۲ — روی واریانت (نه product+color_option)."""

    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="items")
    variant = models.ForeignKey("catalog.ProductVariant", on_delete=models.CASCADE, related_name="cart_items")
    quantity = models.PositiveIntegerField(default=1)
    # D-05 §۲ — عیناً Prisma's CartItem.unitPriceSnapshot؛ در D-04 جا مانده
    # بود. صرفاً نمایش سریع سبد نیست — checkout با این مقایسه می‌کند تا
    # PRICE_CHANGED را تشخیص دهد (قیمت واقعی چک‌اوت همیشه از واریانت زنده
    # خوانده می‌شود، این فقط برای «آیا از وقتی افزوده شد عوض شده؟» است).
    unit_price_snapshot = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ["cart", "variant"]

    def __str__(self):
        return f"{self.variant} x{self.quantity}"


def generate_order_number() -> str:
    """D-05 §۲ — `ARB-` + ۸ رقم یکتا (سند تسک). قالب قبلی وایب
    (`ARB-YYMMDD-<6hex>`) عمداً عوض شد تا دقیقاً با سند مطابق باشد؛ چون سند
    خودش می‌گوید «قالب شماره را مدیر پروژه تأیید کند»، این تصمیم در
    docs/QUESTIONS.md ثبت شده — رقم‌ها همیشه لاتین (قاعده‌ی ۹)."""
    return f"ARB-{secrets.randbelow(10**8):08d}"


# D-05 §۱ — دقیقاً packages/contracts/src/common/enums.ts's ORDER_STATUS_VALUES
# (و بنابراین apps/api/prisma/schema/05-order.prisma's OrderStatus). ماشین‌حالت
# واقعی (گذارهای مجاز) در order_status.py است، نه اینجا — این فقط فهرست مقادیر.
ORDER_STATUS_CHOICES = [
    ("PENDING", "ثبت شده"),
    ("AWAITING_PAYMENT", "در انتظار پرداخت"),
    ("PAYMENT_REVIEW", "در حال بررسی پرداخت"),
    ("PAID", "پرداخت تأیید شد"),
    ("PROCESSING", "در حال پردازش"),
    ("READY_TO_SHIP", "آماده ارسال"),
    ("SHIPPED", "ارسال شد"),
    ("DELIVERED", "تحویل داده شد"),
    ("CANCELLED", "لغو شد"),
]

# مستقل از OrderStatus (تصمیم ب، T-003) — هرگز مستقیم Order.status را ست نمی‌کند.
PAYMENT_STATUS_CHOICES = [
    ("UNPAID", "در انتظار پرداخت"),
    ("RECEIPT_UPLOADED", "رسید ارسال شده"),
    ("UNDER_REVIEW", "در حال بررسی"),
    ("CONFIRMED", "تأیید شده"),
    # AUDIT-2 — فقط Order.payment_status: بخشی پرداخت شده (پرداخت ترکیبی).
    ("PARTIALLY_PAID", "پرداخت بخشی"),
    # AUDIT-2 — فقط Payment.status: پرداخت آنلاین ناموفق / ردیف کنار گذاشته‌شده
    # (مثلاً باقی‌مانده‌ی آنلاین که به واریز مستقیم منتقل شد).
    ("FAILED", "ناموفق"),
    ("VOID", "باطل"),
]

PAYMENT_METHOD_CHOICES = [
    ("MANUAL_CARD_TO_CARD", "کارت‌به‌کارت"),
    ("GATEWAY", "درگاه"),
]

# مقدار عمومی/قرارداد فقط NONE/BALEPAY است (packages/contracts/src/common/
# enums.ts's PAYMENT_PROVIDER_VALUES) — providerهای واقعی وایب (زرین‌پال و
# بقیه) کدشان می‌ماند (`PAYMENT_GATEWAY_CHOICES` پایین) اما در این فیلد
# عمومی هرگز نام نمی‌شوند، چون در چک‌اوت هرگز روشن نیستند (D-05.md §۳).
PAYMENT_PROVIDER_CHOICES = [
    ("NONE", "بدون درگاه"),
    ("BALEPAY", "بله‌پی"),
]

RECEIPT_STATUS_CHOICES = [
    ("PENDING", "در انتظار بررسی"),
    ("APPROVED", "تأییدشده"),
    ("REJECTED", "ردشده"),
]

RETURN_STATUS_CHOICES = [
    ("REQUESTED", "درخواست ثبت شد"),
    ("APPROVED", "درخواست تأیید شد"),
    ("REJECTED", "درخواست رد شد"),
    ("RECEIVED", "کالا دریافت شد"),
    ("REFUNDED", "مبلغ بازگردانده شد"),
]

# providerهای واقعی درگاه (identity پلاگین apps/orders/providers) — چهارتای
# وایب می‌مانند در کد (D-05.md §۳: «می‌مانند و خاموش‌اند») + بله‌پی تازه.
# این فیلد داخلی/پیاده‌سازی است؛ فیلد عمومی `Payment.provider` بالا
# (NONE/BALEPAY) چیزی است که در قرارداد API دیده می‌شود.
PAYMENT_GATEWAY_CHOICES = [
    ("ZARINPAL", "زرین‌پال"),
    ("IDPAY", "آیدی‌پی"),
    ("SNAPPPAY", "اسنپ‌پی"),
    ("DIGIPAY", "دیجی‌پی"),
    ("BALEPAY", "بله‌پی"),
]

# E-02 §۴ — فاکتور شخصی/حقوقی (Q-22 D-05 حل شد؛ سند تسک صریح می‌خواهد).
# بدون معادل Prisma (الحاقیه‌ی Django) — طراحی (Checkout.dc.html) این را
# می‌خواهد، مدل داده باید عقب بماند تا آن، نه برعکس.
# AUDIT-2 — سه روش پرداخت (AUDIT.md §۵).
PAYMENT_PLAN_CHOICES = [
    ("ONLINE", "پرداخت آنلاین"),
    ("BANK_TRANSFER", "واریز مستقیم به حساب"),
    ("COMBINED", "پرداخت ترکیبی"),
]

INVOICE_TYPE_CHOICES = [
    ("PERSONAL", "شخصی"),
    ("CORPORATE", "حقوقی"),
]


class Order(models.Model):
    """D-05 §۱ — عیناً `apps/api/prisma/schema/05-order.prisma`'س Order.
    آدرس به‌صورت Snapshot در خود سفارش کپی می‌شود (نه FK به Address) — اصل
    Price Snapshot تعمیم‌یافته به آدرس، چون آدرس کاربر ممکن است بعداً
    ویرایش/حذف شود ولی سفارش قدیمی نباید عوض شود."""

    order_number = models.CharField(max_length=30, unique=True, default=generate_order_number, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    status = models.CharField(max_length=20, choices=ORDER_STATUS_CHOICES, default="PENDING")
    # تصمیم ب (T-003) — منبع حقیقت پرداخت Payment.status است؛ این فیلد هرگز
    # مستقیم از Payment ست نمی‌شود، فقط توسط order_status.py synchronize می‌شود.
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default="UNPAID")
    payment_plan = models.CharField(max_length=20, choices=PAYMENT_PLAN_CHOICES, default="BANK_TRANSFER")

    shipping_recipient_name = models.CharField(max_length=100)
    shipping_mobile = models.CharField(max_length=20)
    shipping_province = models.CharField(max_length=100)
    shipping_city = models.CharField(max_length=100)
    shipping_address_line = models.CharField(max_length=500)
    shipping_postal_code = models.CharField(max_length=10, blank=True, null=True)

    subtotal = models.PositiveIntegerField()
    discount_total = models.PositiveIntegerField(default=0)
    shipping_cost = models.PositiveIntegerField(default=0)
    # الحاقیه‌ی Django (نه در Prisma) — Snapshot نام روش ارسالِ انتخاب‌شده در
    # چک‌اوت، همان اصل Price Snapshot: `Cart.shipping_method` بعد از ثبت
    # سفارش خالی می‌شود و ShippingMethod ممکن است بعداً ویرایش/حذف شود.
    # روش ارسال («تحویل حضوری»، «ارسال فوری تهران») با شرکت حمل
    # (`Shipment.provider`، هنگام ارسال) یکی نیست. سفارش‌های قبل از این
    # فیلد خالی‌اند و اسناد آن ردیف را پنهان می‌کنند.
    shipping_method_name = models.CharField(max_length=100, blank=True, default="")
    final_total = models.PositiveIntegerField()
    # درخواست مدیر — پیش‌فروش دلاری: قیمت با مشتری دلاری بسته شده (مثلاً
    # لپ‌تاپ آکبند که هنوز از دبی نرسیده)، نه قیمت زنده‌ی کاتالوگ. وقتی پر
    # باشد، subtotal/final_total (تومان) دیگر «قیمت قطعی» نیستند، فقط
    # مجموع واقعیِ تومانِ دریافت‌شده تا این لحظه‌اند (UsdPayment.amount_toman
    # جمع می‌شود) — چون ریت دلار موقع رسیدن بار هنوز معلوم نیست. هر سفارش
    # دلاری دقیقاً یک قلم دارد؛ چند قلم دلاری هم‌زمان پشتیبانی نمی‌شود.
    price_usd = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    # تصمیم ج (Prisma) — دلیل لغو، مثلاً "PAYMENT_TIMEOUT" (Celery beat خودکار).
    cancel_reason = models.CharField(max_length=255, blank=True, null=True)

    # الحاقیه‌ی Django (نه در Prisma — آن‌جا فقط از OrderStatusHistory
    # استخراج می‌شود). این سه denormalize شده‌اند چون گزارش‌های ادمین وایب
    # (dashboard.py، customer_statement.py) روی aggregate/filter در سطح
    # دیتابیس روی این تاریخ‌ها ساخته شده‌اند — کوئری روی OrderStatusHistory
    # برای هر گزارش scan/subquery اضافه می‌خواست بدون سود واقعی؛
    # order_status.py تنها نویسنده است.
    paid_at = models.DateTimeField(blank=True, null=True)
    shipped_at = models.DateTimeField(blank=True, null=True)
    delivered_at = models.DateTimeField(blank=True, null=True)

    # E-03 §۲ — پیامک «سفارش تازه» به مدیر دقیقاً یک بار می‌رود، نه به ازای
    # هر گذار. چون تنها راه رسیدن به PAID از PAYMENT_REVIEW می‌گذرد
    # (order_status.py's ORDER_STATUS_TRANSITIONS)، معمولاً همان اولین بار
    # که PAYMENT_REVIEW می‌شود کافی است؛ اما رسید ردشده می‌تواند سفارش را
    # AWAITING_PAYMENT→PAYMENT_REVIEW چند بار برگرداند، پس یک پرچم واقعی
    # لازم است، نه فقط تکیه به لبه‌ی گذار.
    admin_notified_at = models.DateTimeField(blank=True, null=True)

    # Invoice PDF رندرش گران است (Playwright) و بعد از پرداخت عملاً ثابت
    # می‌ماند — الحاقیه‌ی Django (نه در Prisma)، cache برای apps.documents.
    invoice_pdf = models.FileField(upload_to="invoices/", blank=True, null=True)
    invoice_pdf_generated_at = models.DateTimeField(blank=True, null=True)

    # E-02 §۴ — فاکتور. corporate_* فقط وقتی invoice_type=CORPORATE پر می‌شوند
    # (اعتبارسنجی در CreateOrderBodySchema/سریالایزر، نه CHECK دیتابیس —
    # سفارش‌های PERSONAL همیشه این‌ها را خالی می‌گذارند).
    invoice_type = models.CharField(max_length=10, choices=INVOICE_TYPE_CHOICES, default="PERSONAL")
    company_name = models.CharField(max_length=200, blank=True, null=True)
    national_id = models.CharField(max_length=11, blank=True, null=True, help_text="شناسه ملی شرکت، ۱۱ رقم")
    economic_code = models.CharField(max_length=30, blank=True, null=True)
    registration_number = models.CharField(max_length=30, blank=True, null=True)

    # E-02 §۴ — ضد دوبار کلیک: کلاینت هدر Idempotency-Key می‌فرستد؛ تلاش
    # دوم با همان کلید همان سفارش را برمی‌گرداند، سفارش دوم نمی‌سازد.
    # بدون هدر (کلاینت‌های قدیمی‌تر) همچنان کار می‌کند — null یعنی بدون کلید.
    idempotency_key = models.CharField(max_length=100, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["order_number"]),
            models.Index(fields=["user"]),
            models.Index(fields=["status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="unique_order_idempotency_key_per_user",
            ),
        ]

    def __str__(self):
        return self.order_number

    @property
    def usd_paid_total(self):
        from decimal import Decimal

        from django.db.models import Sum

        return self.usd_payments.aggregate(total=Sum("amount_usd"))["total"] or Decimal("0")

    @property
    def usd_outstanding(self):
        from decimal import Decimal

        if self.price_usd is None:
            return Decimal("0")
        return self.price_usd - self.usd_paid_total

    @property
    def usd_settled(self) -> bool:
        return self.price_usd is not None and self.usd_outstanding <= 0


class OrderDiscountLine(models.Model):
    """درخواست مدیر — سفارش دستی باید بتواند چند تخفیف جدا و برچسب‌دار داشته
    باشد (نه فقط یک `Order.discount_total` خام)، مثلاً «تخفیف بابت کیف
    اشانتیون» و «تخفیف نقدی» در یک سفارش، هرکدام مبلغ و برچسب خودشان را
    روی فاکتور نشان بدهند تا مشتری ارزش واقعی هرکدام را بفهمد. مجموع این
    ردیف‌ها همان `Order.discount_total` است (در admin_create_order ست
    می‌شود) — این مدل فقط شکستن همان عدد به اجزای قابل‌نمایش است."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="discount_lines")
    label = models.CharField(max_length=200)
    amount = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"{self.label}: {self.amount}"


class UsdPayment(models.Model):
    """درخواست مدیر — پیش‌فروش دلاری: هر قسط دلاری با نرخ تبدیل همان لحظه
    (snapshot، نه نرخ زنده‌ی بعدی) ثبت می‌شود — چون همین نرخ واقعاً استفاده
    شده برای تبدیل تومان دریافتی. مجموع amount_toman همین ردیف‌ها، تومان
    واقعاً دریافت‌شده‌ی سفارش را می‌سازد (Order.subtotal/final_total)."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="usd_payments")
    amount_usd = models.DecimalField(max_digits=10, decimal_places=2)
    fx_rate_toman = models.PositiveIntegerField(help_text="نرخ تومان به ازای هر دلار، لحظه‌ی دریافت همین قسط")
    amount_toman = models.PositiveIntegerField()
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["order"])]

    def __str__(self):
        return f"{self.order.order_number}: ${self.amount_usd}"


class OrderItem(models.Model):
    """Snapshot کامل — تغییر بعدی محصول/واریانت را تحت‌تأثیر قرار نمی‌دهد.
    `variant` عمداً nullable می‌ماند: اگر واریانت بعداً حذف شد، سفارش قدیمی
    باید هنوز بگوید مشتری چه خریده (الحاقیه، هشدار)."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    variant = models.ForeignKey(
        "catalog.ProductVariant", on_delete=models.SET_NULL, blank=True, null=True, related_name="order_items"
    )
    product_name_snapshot = models.CharField(max_length=200)
    variant_name_snapshot = models.CharField(max_length=200, blank=True, null=True)
    sku_snapshot = models.CharField(max_length=50)
    spec_snapshot = models.JSONField(blank=True, null=True)
    unit_price = models.PositiveIntegerField()
    quantity = models.PositiveIntegerField(default=1)
    discount = models.PositiveIntegerField(default=0)
    final_price = models.PositiveIntegerField()
    # درخواست مدیر — سفارش دستی: وضعیت واقعی همین واحدِ فیزیکی فروخته‌شده
    # (نه محصول کلی در کاتالوگ) ممکن است بهتر/بدتر از نمونه‌ی عمومی باشد
    # (مثلاً پرو ۷ پلاسی که باتری/هاردش سالم‌تر است و گران‌تر فروخته می‌شود)؛
    # روی فاکتور زیر عنوان محصول نمایش داده می‌شود تا ارزش واقعی برای مشتری
    # روشن باشد. اختیاری و فقط برای سفارش‌های دستی پر می‌شود.
    grade = models.CharField(max_length=20, blank=True)
    battery_health_percent = models.PositiveSmallIntegerField(blank=True, null=True)
    battery_cycle_count = models.PositiveIntegerField(blank=True, null=True)
    storage_health_percent = models.PositiveSmallIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["order"]), models.Index(fields=["variant"])]

    def __str__(self):
        return f"{self.product_name_snapshot} x{self.quantity}"

    @property
    def subtotal(self) -> int:
        return self.unit_price * self.quantity


def _generate_certificate_id() -> str:
    # E-03 §۳ — «یکتا، غیرقابل‌حدس» — secrets (نه random) روی الفبای بدون
    # حرف/رقم شبیه‌به‌هم (بدون 0/O/1/I/L) تا هم امن باشد هم روی کارت چاپی
    # قابل‌خواندن با دست بماند.
    import secrets

    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    suffix = "".join(secrets.choice(alphabet) for _ in range(10))
    return f"ARB-W-{suffix}"


class OrderItemUnit(models.Model):
    """E-03 §۳ — یک ردیف به ازای هر عدد از هر قلم سفارش (quantity=2 یعنی دو
    ردیف)، هر کدام سریال/شناسه‌ی کارت گارانتی خودش را دارد. ورود سریال از
    پنل ادمین (بچ ۰۴) — فعلاً Django admin هم کافی است (سند تسک §۳)."""

    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name="units")
    serial_number = models.CharField(max_length=100, blank=True, null=True)
    # درخواست مدیر — دستگاه‌های سرفیس کیبورد (تایپ‌کاور) جدا با سریال خودش
    # دارند؛ اختیاری و مستقل از serial_number اصلی دستگاه.
    keyboard_serial_number = models.CharField(max_length=100, blank=True, null=True)
    certificate_id = models.CharField(max_length=20, unique=True, default=_generate_certificate_id)
    # درخواست مدیر — بعضی مشتری‌ها گارانتی/مهلت تست غیر از پیش‌فرض محصول/سایت
    # می‌گیرند (مثلاً ۳ ماه به‌جای گارانتی استاندارد محصول). خالی یعنی از
    # پیش‌فرض (Product.warranty_months / SiteSettings.test_period_days)
    # استفاده شود — ر.ک. apps/documents/warranty_card.py's build_warranty_card.
    warranty_months_override = models.PositiveSmallIntegerField(blank=True, null=True)
    test_period_days_override = models.PositiveSmallIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["order_item"])]
        constraints = [
            # AUDIT §۱۲.۱۴ — یک سریال فیزیکی فقط یک واحد (بدون حساسیت به حروف).
            models.UniqueConstraint(
                Upper("serial_number"),
                condition=Q(serial_number__isnull=False) & ~Q(serial_number=""),
                name="orderitemunit_serial_unique_ci",
            ),
            models.UniqueConstraint(
                Upper("keyboard_serial_number"),
                condition=Q(keyboard_serial_number__isnull=False) & ~Q(keyboard_serial_number=""),
                name="orderitemunit_keyboard_serial_unique_ci",
            ),
        ]

    def __str__(self):
        return self.certificate_id


class OrderStatusHistory(models.Model):
    """§۱۱.۵۱ — هر تغییر وضعیت یک ردیف؛ `order_status.py` تنها نویسنده است."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="status_history")
    from_status = models.CharField(max_length=20, choices=ORDER_STATUS_CHOICES, blank=True, null=True)
    to_status = models.CharField(max_length=20, choices=ORDER_STATUS_CHOICES)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="order_status_changes"
    )
    note = models.CharField(max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["order", "created_at"])]

    def __str__(self):
        return f"{self.order.order_number}: {self.from_status} -> {self.to_status}"


class Payment(models.Model):
    """§۸.۴۶ + الحاقیه بخش ۴ — انتزاع درگاه، شکل داده فقط. `gateway`
    identity واقعی پلاگین است (apps/orders/providers) — کارت‌به‌کارت
    مقدارش خالی می‌ماند؛ `provider` مقدار عمومی/قرارداد (NONE/BALEPAY) است،
    از `gateway` مشتق می‌شود (`sync_provider`)."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="payments")
    method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES)
    provider = models.CharField(max_length=10, choices=PAYMENT_PROVIDER_CHOICES, default="NONE")
    # providerهای وایب (Zarinpal و بقیه) کدشان می‌ماند، اما هرگز از چک‌اوت
    # جدید انتخاب نمی‌شوند (ApiCredential غیرفعال) — این فیلد فقط برای
    # gateway واقعاً استفاده‌شده (بله‌پی) یا خالی (کارت‌به‌کارت) پر می‌شود.
    gateway = models.CharField(max_length=20, choices=PAYMENT_GATEWAY_CHOICES, blank=True, null=True)
    status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default="UNPAID")
    amount = models.PositiveIntegerField()
    provider_ref = models.CharField(max_length=100, blank=True, null=True)
    provider_payload = models.JSONField(blank=True, null=True)
    paid_at = models.DateTimeField(blank=True, null=True)
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["order"])]

    @property
    def is_online(self) -> bool:
        return self.method == "GATEWAY"

    def __str__(self):
        return f"{self.order.order_number} — {self.method} ({self.status})"


def private_storage() -> FileSystemStorage:
    """G-03 — خارج از MEDIA_ROOT؛ فقط از طریق endpoint احرازهویت‌شده خوانده می‌شود."""
    return FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT, base_url=None)


def _receipt_upload_path(instance: "PaymentReceipt", filename: str) -> str:
    # نام تصادفی؛ فقط پسوندِ نوعِ تشخیص‌داده‌شده (services.sniff_receipt_type) می‌ماند.
    ext = os.path.splitext(filename)[1].lower()[:5]
    return f"receipts/{instance.payment.order.order_number}/{uuid.uuid4().hex}{ext}"


class PaymentReceipt(models.Model):
    """§۸.۴۷/۸.۴۸ — رسید پرداخت دستی. `file` در `receipts/private/` ذخیره
    می‌شود، خارج از هر مسیر public که مستقیم سرو شود (D-05 §۳: «نه عمومی»)
    — apps/public_api/receipt_storage.py دسترسی را از طریق یک endpoint
    احراز‌هویت‌شده می‌دهد، نه لینک مستقیم media."""

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="receipts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="uploaded_receipts")
    file = models.FileField(upload_to=_receipt_upload_path, storage=private_storage)
    amount = models.PositiveIntegerField()
    uploaded_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=10, choices=RECEIPT_STATUS_CHOICES, default="PENDING")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="reviewed_receipts",
    )
    reviewed_at = models.DateTimeField(blank=True, null=True)
    rejection_reason = models.CharField(max_length=500, blank=True, null=True)

    class Meta:
        indexes = [models.Index(fields=["payment"])]

    def __str__(self):
        return f"Receipt({self.payment.order.order_number}, {self.status})"


class Shipment(models.Model):
    """§۸.۴۹ تا §۸.۵۱ — یک سفارش یک Shipment (بدون مرسوله‌ی چندتکه). عمداً
    فیلد status جدا ندارد — SHIPPED/DELIVERED همین حالا در Order.status
    است؛ فیلد سوم یعنی نقض Single Source of Truth (همان استدلال Prisma)."""

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="shipment")
    provider = models.CharField(max_length=100, help_text="نام شرکت پستی/باربری")
    cost = models.PositiveIntegerField(default=0)
    tracking_number = models.CharField(max_length=100, blank=True, null=True)
    tracking_url = models.CharField(max_length=500, blank=True, null=True)
    shipped_at = models.DateTimeField(blank=True, null=True)
    delivered_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Shipment({self.order.order_number})"


class Return(models.Model):
    """§۸.۵۲ — قلم‌به‌قلم، از طریق `ReturnItem` (چون سفارش می‌تواند فقط
    جزئاً مرجوع شود). مستقل از Order.status (پایانی‌ترین وضعیت DELIVERED
    است؛ Return هیچ‌وقت Order.status را عوض نمی‌کند)."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="returns")
    reason = models.CharField(max_length=500)
    description = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=10, choices=RETURN_STATUS_CHOICES, default="REQUESTED")
    admin_note = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["order"])]

    def __str__(self):
        return f"Return({self.order.order_number}, {self.status})"


class ReturnItem(models.Model):
    """اتصال Return↔OrderItem با تعداد — ممکن است فقط بخشی از تعداد
    سفارش‌شده مرجوع شود، برخلاف M2M ساده‌ی نسخه‌ی قبلی."""

    return_request = models.ForeignKey(Return, on_delete=models.CASCADE, related_name="items")
    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name="return_items")
    quantity = models.PositiveIntegerField()
    # F-04 — تأیید/رد قلم‌به‌قلم (الحاقیه‌ی Django). فقط قلم‌های تأییدشده در
    # RECEIVED به انبار برمی‌گردند (STOCK_IN).
    decision = models.CharField(
        max_length=10, choices=[("PENDING", "در انتظار"), ("APPROVED", "تأیید"), ("REJECTED", "رد")], default="PENDING"
    )

    class Meta:
        unique_together = ["return_request", "order_item"]

    def __str__(self):
        return f"{self.order_item} x{self.quantity} ({self.return_request.status})"


class CouponUsage(models.Model):
    """D-05 §۴ — یک ردیف به ازای هر استفاده‌ی موفق؛ سقف کل/هر کاربر از
    شمارش همین جدول enforce می‌شود (`Coupon.is_exhausted`، `content/models.py`)،
    نه یک شمارنده‌ی جدا که می‌تواند drift کند. در apps/orders نه apps/content
    چون به Order وابسته است (از circular import با ForeignKey رشته‌ای رد شده)."""

    coupon = models.ForeignKey("content.Coupon", on_delete=models.CASCADE, related_name="usages")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="coupon_usages")
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="coupon_usages")
    discount_amount = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ["coupon", "order"]
        indexes = [models.Index(fields=["user"])]

    def __str__(self):
        return f"{self.coupon.code} on {self.order.order_number}"


def _bale_token() -> str:
    # ۲۴ بایت تصادفی → ۳۲ کاراکتر URL-safe؛ پارامتر start بله فقط [A-Za-z0-9_-] تا ۶۴.
    return secrets.token_urlsafe(24)


def _bale_payload() -> str:
    return secrets.token_hex(16)


BALE_SESSION_STATUS_CHOICES = [
    ("CREATED", "ساخته شد"),
    ("INVOICE_SENT", "فاکتور در بله ارسال شد"),
    ("PRECHECKOUT_OK", "در حال پرداخت"),
    ("PAID", "پرداخت شد"),
    ("FAILED", "ناموفق"),
    ("EXPIRED", "منقضی"),
    # پول گرفته شد ولی با سفارش نمی‌خواند — تطبیق دستی ادمین (هرگز خودکار PAID نمی‌شود).
    ("NEEDS_REVIEW", "نیازمند بررسی"),
]


class BalePaySession(models.Model):
    """AUDIT-2 §۴/§۹/§۱۰ — یک تلاش پرداخت آنلاین در «بله» برای یک Payment.

    مشتری با لینک `ble.ir/<bot>?start=<token>` وارد ربات می‌شود؛ ربات گفت‌وگو
    را به همین جلسه می‌چسباند و فاکتور (مبلغ از سرور) می‌فرستد. فقط
    SuccessfulPayment معتبر (payload + مبلغ + گفت‌وگو) پرداخت را تأیید
    می‌کند؛ `provider_payment_charge_id` یکتاست (ضد پرداخت/وب‌هوک تکراری).
    شماره‌ی تلفن هرگز chat_id فرض نمی‌شود و chat_id هرگز به فرانت نمی‌رود."""

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="bale_sessions")
    token = models.CharField(max_length=64, unique=True, default=_bale_token, editable=False)
    invoice_payload = models.CharField(max_length=64, unique=True, default=_bale_payload, editable=False)
    chat_id = models.BigIntegerField(blank=True, null=True)
    amount_rial = models.PositiveBigIntegerField()
    status = models.CharField(max_length=20, choices=BALE_SESSION_STATUS_CHOICES, default="CREATED")
    expires_at = models.DateTimeField()
    provider_payment_charge_id = models.CharField(max_length=100, unique=True, blank=True, null=True)
    telegram_payment_charge_id = models.CharField(max_length=100, blank=True, default="")
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    paid_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"{self.payment.order.order_number} bale {self.status}"


class BaleUpdate(models.Model):
    """AUDIT-2 §۹ — ضد تکرار وب‌هوک: هر update_id بله فقط یک بار پردازش می‌شود."""

    update_id = models.BigIntegerField(unique=True)
    kind = models.CharField(max_length=30, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

