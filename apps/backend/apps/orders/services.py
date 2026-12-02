import secrets
from decimal import Decimal

from django.conf import settings as django_settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.catalog.pricing import live_price

from .models import Cart, CartItem, Order, OrderItem, Payment, PaymentReceipt, UsdPayment


@transaction.atomic
def merge_guest_cart_into_user(session_key: str, user) -> None:
    """Called from OtpVerifyView (apps.public_api.auth_views) — 'merge on
    login' means at login, not a separate endpoint the frontend has to
    remember to call (D-04 §۱/§۳)."""
    if not session_key:
        return
    guest_cart = Cart.objects.filter(user=None, session_key=session_key).first()
    if not guest_cart:
        return

    from apps.public_api.cart_service import MAX_ITEM_QUANTITY, available_quantity_for

    user_cart, _ = Cart.objects.get_or_create(user=user)
    for guest_item in guest_cart.items.select_related("variant__inventory"):
        variant = guest_item.variant
        existing = CartItem.objects.filter(cart=user_cart, variant=variant).first()
        merged_quantity = (existing.quantity if existing else 0) + guest_item.quantity
        cap = min(MAX_ITEM_QUANTITY, available_quantity_for(variant))
        merged_quantity = min(merged_quantity, cap)
        if merged_quantity <= 0:
            continue
        if existing:
            existing.quantity = merged_quantity
            existing.unit_price_snapshot = live_price(variant)[0]
            existing.save(update_fields=["quantity", "unit_price_snapshot"])
        else:
            CartItem.objects.create(
                cart=user_cart, variant=variant, quantity=merged_quantity, unit_price_snapshot=live_price(variant)[0]
            )

    guest_cart.delete()


class CheckoutError(Exception):
    """خطای عمومی چک‌اوت — کد آن مستقیم روی یک ErrorCode قرارداد نگاشت
    می‌شود (لایه‌ی view، apps/public_api/order_views.py)."""

    def __init__(self, code: str, message: str, field: str | None = None):
        self.code = code
        self.message = message
        self.field = field
        super().__init__(message)


class PriceChangedError(Exception):
    """D-05 §۲ — قیمت حداقل یک آیتم از وقتی به سبد افزوده شد عوض شده؛
    سفارش ساخته نمی‌شود، فرانت باید سبد را دوباره نشان دهد."""

    def __init__(self, changes: list[dict]):
        self.changes = changes
        super().__init__("قیمت برخی اقلام تغییر کرده است.")


class InsufficientStockCheckoutError(Exception):
    def __init__(self, shortages: list[dict]):
        self.shortages = shortages
        super().__init__("موجودی برخی اقلام کافی نیست.")


def validate_coupon(code: str, user, subtotal: int) -> tuple["Coupon", int]:  # noqa: F821
    """D-05 §۴ — طبق Prisma: کوپن به کل سبد اعمال می‌شود (بدون محدودسازی
    دسته/محصول — نسخه‌ی قبلی وایب این محدودیت را داشت، حذف شد تا دقیقاً با
    قرارداد یکی باشد، ر.ک. apps/content/models.py's Coupon docstring)."""
    from apps.content.models import Coupon

    try:
        coupon = Coupon.objects.get(code__iexact=code, is_active=True)
    except Coupon.DoesNotExist:
        raise CheckoutError("COUPON_INVALID", "کد تخفیف معتبر نیست.", field="couponCode") from None

    now = timezone.now()
    if coupon.start_date and now < coupon.start_date:
        raise CheckoutError("COUPON_INVALID", "این کد هنوز فعال نشده است.", field="couponCode")
    if coupon.end_date and now > coupon.end_date:
        raise CheckoutError("COUPON_INVALID", "این کد منقضی شده است.", field="couponCode")
    if coupon.is_exhausted():
        raise CheckoutError("COUPON_USAGE_LIMIT_REACHED", "سقف استفاده از این کد پر شده است.", field="couponCode")
    if coupon.minimum_order_amount and subtotal < coupon.minimum_order_amount:
        raise CheckoutError(
            "COUPON_MIN_ORDER_NOT_MET",
            f"حداقل مبلغ سفارش برای این کد {coupon.minimum_order_amount:,} تومان است.",
            field="couponCode",
        )
    if coupon.per_user_limit is not None and user is not None:
        used = coupon.usages.filter(user=user).count()
        if used >= coupon.per_user_limit:
            raise CheckoutError(
                "COUPON_USAGE_LIMIT_REACHED", "شما قبلاً از این کد استفاده کرده‌اید.", field="couponCode"
            )

    if coupon.type == "PERCENT":
        discount = subtotal * (coupon.percent_basis_points or 0) // 10_000
        if coupon.maximum_discount_amount:
            discount = min(discount, coupon.maximum_discount_amount)
    else:
        discount = min(coupon.amount_toman or 0, subtotal)

    return coupon, discount


@transaction.atomic
def checkout(
    *,
    user,
    address,
    payment_plan: str,
    shipping_method_id: str | None = None,
    coupon_code: str | None = None,
    idempotency_key: str | None = None,
    invoice_type: str = "PERSONAL",
    company_name: str | None = None,
    national_id: str | None = None,
    economic_code: str | None = None,
    registration_number: str | None = None,
) -> Order:
    """D-05 §۲ / E-02 §۴ — یک تراکنش: قفل Inventory، بررسی موجودی/قیمت،
    ساخت سفارش با snapshot، رزرو موجودی (نه STOCK_OUT — آن در order_status.py
    موقع SHIPPED اتفاق می‌افتد)، خالی‌کردن سبد. قیمت همیشه از واریانت زنده
    خوانده می‌شود؛ `unit_price_snapshot` فقط برای تشخیص PRICE_CHANGED است.

    `idempotency_key`: اگر سفارشی قبلاً با همین (user, key) ساخته شده، همان
    برگردانده می‌شود — بدون لمس دوباره‌ی سبد/موجودی (کلیک دوم روی «ثبت سفارش»
    در شبکه‌ی کند نباید سفارش تکراری بسازد). `shipping_method_id`/`coupon_code`
    وقتی صریح داده نشوند، به انتخاب ذخیره‌شده روی خودِ سبد برمی‌گردند (همان
    چیزی که کاربر در صفحه‌ی سبد انتخاب کرده) — چک‌اوت هرگز مقدار حاضری از
    کلاینت را بدون اعتبارسنجی زنده نمی‌پذیرد."""
    from apps.inventory.models import InsufficientStockError, Inventory
    from apps.settings.models import ShippingMethod

    from . import order_status
    from .models import CouponUsage

    if idempotency_key:
        existing = Order.objects.filter(user=user, idempotency_key=idempotency_key).first()
        if existing:
            return existing

    if invoice_type not in {"PERSONAL", "CORPORATE"}:
        raise CheckoutError("VALIDATION_ERROR", "نوع فاکتور نامعتبر است.", field="invoiceType")
    if invoice_type == "CORPORATE":
        if not company_name or not national_id:
            raise CheckoutError(
                "VALIDATION_ERROR", "برای فاکتور حقوقی، نام شرکت و شناسه ملی الزامی است.", field="companyName"
            )
    else:
        company_name = None
        national_id = None
        economic_code = None
        registration_number = None

    cart = Cart.objects.filter(user=user).first()
    if not cart or not cart.items.exists():
        raise CheckoutError("CART_EMPTY", "سبد خرید شما خالی است.")

    shipping_method = None
    if shipping_method_id:
        shipping_method = ShippingMethod.objects.filter(pk=shipping_method_id, is_active=True).first()
    if not shipping_method and cart.shipping_method_id and cart.shipping_method.is_active:
        shipping_method = cart.shipping_method
    if not shipping_method:
        shipping_method = ShippingMethod.objects.filter(is_active=True).order_by("order", "cost").first()
    if not shipping_method:
        raise CheckoutError("VALIDATION_ERROR", "روش ارسالی در دسترس نیست.", field="shippingMethodId")

    items = list(
        cart.items.select_related("variant__product", "variant__inventory").order_by("id")
    )

    # ترتیب پایدار (بر اساس pk واریانت) برای جلوگیری از deadlock وقتی دو
    # سفارش هم‌زمان چند واریانت مشترک دارند (D-02 §۲: همان الگوی reserve()).
    variant_ids = sorted({item.variant_id for item in items})
    Inventory.objects.select_for_update().filter(variant_id__in=variant_ids).select_related("variant")

    from apps.public_api.cart_service import available_quantity_for

    price_changes: list[dict] = []
    shortages: list[dict] = []
    order_items_data = []
    subtotal = 0
    for item in items:
        variant = item.variant
        current_price = live_price(variant)[0]
        if current_price != item.unit_price_snapshot:
            price_changes.append(
                {"variantId": str(variant.id), "oldPrice": item.unit_price_snapshot, "newPrice": current_price}
            )
        available = available_quantity_for(variant)
        if item.quantity > available:
            shortages.append({"variantId": str(variant.id), "available": available})
        final_price = current_price * item.quantity
        subtotal += final_price
        order_items_data.append(
            {
                "variant": variant,
                "unit_price": current_price,
                "quantity": item.quantity,
                "final_price": final_price,
            }
        )

    if price_changes:
        raise PriceChangedError(price_changes)
    if shortages:
        raise InsufficientStockCheckoutError(shortages)

    effective_coupon_code = coupon_code or (cart.coupon.code if cart.coupon_id else None)
    coupon = None
    discount = 0
    if effective_coupon_code:
        coupon, discount = validate_coupon(effective_coupon_code, user, subtotal)

    shipping_cost = shipping_method.cost
    if shipping_method.free_above is not None and subtotal >= shipping_method.free_above:
        shipping_cost = 0

    final_total = subtotal - discount + shipping_cost

    # AUDIT-2 — روش پرداخت پیش از ساخت سفارش/رزرو موجودی اعتبارسنجی می‌شود
    # (سقف آنلاین و فعال‌بودن روش‌ها سمت سرور؛ مبلغ کلاینت هرگز ملاک نیست).
    from .payment_state import split_for_plan

    split_for_plan(payment_plan, final_total)

    order = Order.objects.create(
        user=user,
        shipping_recipient_name=address.receiver_name,
        shipping_mobile=address.receiver_phone,
        shipping_province=address.province,
        shipping_city=address.city,
        shipping_address_line=address.line,
        shipping_postal_code=address.postal_code,
        subtotal=subtotal,
        discount_total=discount,
        shipping_cost=shipping_cost,
        shipping_method_name=shipping_method.name,
        final_total=final_total,
        invoice_type=invoice_type,
        company_name=company_name,
        national_id=national_id,
        economic_code=economic_code,
        registration_number=registration_number,
        idempotency_key=idempotency_key,
    )

    for data in order_items_data:
        variant = data["variant"]
        product = variant.product
        OrderItem.objects.create(
            order=order,
            variant=variant,
            product_name_snapshot=product.name,
            # نام واریانت (مثلاً «32GB/1TB»)، نه SKU — SKU جای خودش را در
            # sku_snapshot دارد و همه‌ی مصرف‌کننده‌ها (فاکتور، برگه‌ی بسته‌بندی،
            # variantLabel API، کارت گارانتی) این را برچسب واریانت می‌خوانند.
            variant_name_snapshot=variant.name or None,
            sku_snapshot=variant.sku,
            unit_price=data["unit_price"],
            quantity=data["quantity"],
            final_price=data["final_price"],
        )
        try:
            Inventory.objects.reserve(variant, data["quantity"], reference=order.order_number, user=user)
        except InsufficientStockError:
            # بین قفل بالا و همین لحظه رقیبی جلو زد — همان مسیر INSUFFICIENT_STOCK.
            raise InsufficientStockCheckoutError(
                [{"variantId": str(variant.id), "available": available_quantity_for(variant)}]
            ) from None

    if coupon:
        CouponUsage.objects.create(coupon=coupon, user=user, order=order, discount_amount=discount)

    # AUDIT-2 — ترکیب پرداخت از سرور (سقف آنلاین، فعال‌بودن روش‌ها) — هرگز از کلاینت.
    from .payment_state import create_payments

    create_payments(order, payment_plan)

    cart.items.all().delete()
    cart.coupon = None
    cart.shipping_method = None
    cart.save(update_fields=["coupon", "shipping_method", "updated_at"])

    order_status.transition_to(order, "AWAITING_PAYMENT", user=user)
    return order


# ---------- سفارش دستی ادمین (تلفن/واتس‌اپ) ----------


@transaction.atomic
def admin_create_order(
    *,
    staff_user,
    customer_user,
    recipient_name: str,
    recipient_phone: str,
    province: str,
    city: str,
    address_line: str,
    postal_code: str | None,
    items: list[dict],
    payment_plan: str,
    mark_paid: bool,
    discount_lines: list[dict] | None = None,
) -> Order:
    """ادمین سفارشی را که در واتس‌اپ/تلفن مذاکره شده مستقیم ثبت می‌کند —
    بدون سبد خرید و بدون چک‌اوت مشتری (که در نشست جعل‌هویت مسدود است، درست
    هم همین است: ثبت سفارش واقعی باید از مسیر ادمین باشد، نه جای مشتری).
    همان قوانین قیمت/موجودی زنده‌ی checkout() را روی `items` (به‌جای
    CartItem) اعمال می‌کند؛ کوپن ندارد (تخفیف دستی اینجا معنا ندارد).

    `discount_lines` — درخواست مدیر: تخفیف دستی باید برچسب‌دار و چندتایی
    باشد («تخفیف بابت کیف اشانتیون»، «تخفیف نقدی» و...)، نه یک عدد خام.
    قلم اشانتیون (مثل کیف) هم یک OrderItem عادی با قیمت کامل است؛ ارزشش را
    همین یک ردیف تخفیف با همان مبلغ روی فاکتور نشان می‌دهد — نیازی به
    فلگ جدا روی OrderItem نیست."""
    from apps.catalog.models import ProductVariant
    from apps.inventory.models import InsufficientStockError, Inventory

    from . import order_status
    from .models import OrderDiscountLine
    from .payment_state import create_payments, split_for_plan

    if not items:
        raise CheckoutError("VALIDATION_ERROR", "حداقل یک قلم برای سفارش لازم است.", field="items")

    variant_ids = sorted({int(row["variant_id"]) for row in items})
    Inventory.objects.select_for_update().filter(variant_id__in=variant_ids).select_related("variant")
    variants = {
        v.pk: v
        for v in ProductVariant.objects.select_related("product", "inventory").filter(
            pk__in=variant_ids, deleted_at__isnull=True, product__deleted_at__isnull=True
        )
    }

    from apps.public_api.cart_service import available_quantity_for

    shortages: list[dict] = []
    order_items_data = []
    subtotal = 0
    for row in items:
        variant = variants.get(int(row["variant_id"]))
        quantity = int(row["quantity"])
        if not variant or quantity < 1:
            raise CheckoutError("VALIDATION_ERROR", "قلم سفارش نامعتبر است.", field="items")
        available = available_quantity_for(variant)
        if quantity > available:
            shortages.append({"variantId": str(variant.id), "available": available})
        # درخواست مدیر — همین واحدِ فیزیکی ممکن است بهتر/بدتر از وضعیت عمومی
        # محصول باشد (مثلاً باتری/هارد سالم‌تر) و قیمتش دستی فرق کند؛ قیمت
        # زنده‌ی کاتالوگ فقط پیش‌فرض است، نه الزام.
        override = row.get("unit_price")
        if override is not None:
            price = int(override)
            if price <= 0:
                raise CheckoutError("VALIDATION_ERROR", "قیمت واحد باید مثبت باشد.", field="items")
        else:
            price = live_price(variant)[0]
        final_price = price * quantity
        subtotal += final_price
        order_items_data.append({
            "variant": variant,
            "unit_price": price,
            "quantity": quantity,
            "final_price": final_price,
            "grade": str(row.get("grade") or "").strip(),
            "battery_health_percent": row.get("battery_health_percent"),
            "battery_cycle_count": row.get("battery_cycle_count"),
            "storage_health_percent": row.get("storage_health_percent"),
        })

    if shortages:
        raise InsufficientStockCheckoutError(shortages)

    clean_discount_lines = []
    for line in discount_lines or []:
        label = str(line.get("label", "") or "").strip()
        amount = int(line.get("amount", 0) or 0)
        if not label or amount <= 0:
            raise CheckoutError("VALIDATION_ERROR", "برچسب و مبلغ هر ردیف تخفیف الزامی است.", field="discountLines")
        clean_discount_lines.append({"label": label, "amount": amount})
    discount_total = sum(line["amount"] for line in clean_discount_lines)
    if discount_total > subtotal:
        raise CheckoutError("VALIDATION_ERROR", "مجموع تخفیف‌ها نمی‌تواند از جمع سفارش بیشتر باشد.", field="discountLines")

    final_total = subtotal - discount_total
    split_for_plan(payment_plan, final_total)

    order = Order.objects.create(
        user=customer_user,
        shipping_recipient_name=recipient_name,
        shipping_mobile=recipient_phone,
        shipping_province=province,
        shipping_city=city,
        shipping_address_line=address_line,
        shipping_postal_code=postal_code,
        subtotal=subtotal,
        discount_total=discount_total,
        shipping_cost=0,
        shipping_method_name="ثبت دستی (واتس‌اپ/تلفن)",
        final_total=final_total,
    )
    for line in clean_discount_lines:
        OrderDiscountLine.objects.create(order=order, label=line["label"], amount=line["amount"])

    for data in order_items_data:
        variant = data["variant"]
        product = variant.product
        OrderItem.objects.create(
            order=order,
            variant=variant,
            product_name_snapshot=product.name,
            variant_name_snapshot=variant.name or None,
            sku_snapshot=variant.sku,
            unit_price=data["unit_price"],
            quantity=data["quantity"],
            final_price=data["final_price"],
            grade=data["grade"],
            battery_health_percent=data["battery_health_percent"],
            battery_cycle_count=data["battery_cycle_count"],
            storage_health_percent=data["storage_health_percent"],
        )
        try:
            Inventory.objects.reserve(variant, data["quantity"], reference=order.order_number, user=staff_user)
        except InsufficientStockError:
            raise InsufficientStockCheckoutError(
                [{"variantId": str(variant.id), "available": available_quantity_for(variant)}]
            ) from None

    create_payments(order, payment_plan)
    order_status.transition_to(order, "AWAITING_PAYMENT", user=staff_user, note="سفارش دستی توسط ادمین")

    if mark_paid:
        from . import payment_state

        for payment in payment_state.active_payments(order):
            payment_state.confirm_payment(
                payment, provider_ref="manual", user=staff_user, note="سفارش دستی — پرداخت قبلاً دریافت شده"
            )
        order.refresh_from_db()

    return order


# ---------- پیش‌فروش دلاری ----------


@transaction.atomic
def admin_create_usd_presale_order(
    *,
    staff_user,
    customer_user,
    recipient_name: str,
    recipient_phone: str,
    province: str,
    city: str,
    address_line: str,
    postal_code: str | None,
    variant_id: int,
    price_usd: Decimal,
    initial_payment_usd: Decimal,
    initial_fx_rate_toman: int,
) -> Order:
    """درخواست مدیر — قیمت لپ‌تاپ آکبند با مشتری دلاری بسته شده (معمولاً
    پیش‌فروش، هنوز از دبی نرسیده)؛ ریت نهایی موقع رسیدن بار معلوم نیست، پس
    مبلغ تومانیِ قطعی هم معلوم نیست — فقط همین قسط اول با همین نرخ لحظه
    ثبت می‌شود. دقیقاً یک قلم (تعداد ۱)، چون ریاضیِ قسط/نرخ فقط برای «کل
    سفارش» ساده و بدون ابهام می‌ماند."""
    from apps.catalog.models import ProductVariant

    from . import order_status

    if price_usd <= 0:
        raise CheckoutError("VALIDATION_ERROR", "قیمت دلاری باید مثبت باشد.", field="priceUsd")
    if initial_payment_usd <= 0 or initial_fx_rate_toman <= 0:
        raise CheckoutError("VALIDATION_ERROR", "مبلغ و نرخ پرداخت اولیه الزامی‌اند.", field="initialPaymentUsd")
    if initial_payment_usd > price_usd:
        raise CheckoutError(
            "VALIDATION_ERROR", "پرداخت اولیه نمی‌تواند از قیمت کل دلاری بیشتر باشد.", field="initialPaymentUsd"
        )
    if not recipient_name or not province or not city or not address_line:
        raise CheckoutError("VALIDATION_ERROR", "گیرنده، استان، شهر و نشانی الزامی‌اند.")

    try:
        variant = ProductVariant.objects.select_related("product").get(
            pk=variant_id, deleted_at__isnull=True, product__deleted_at__isnull=True
        )
    except ProductVariant.DoesNotExist:
        raise CheckoutError("VALIDATION_ERROR", "محصول یافت نشد.", field="variantId")

    initial_amount_toman = round(initial_payment_usd * initial_fx_rate_toman)

    order = Order.objects.create(
        user=customer_user,
        shipping_recipient_name=recipient_name,
        shipping_mobile=recipient_phone,
        shipping_province=province,
        shipping_city=city,
        shipping_address_line=address_line,
        shipping_postal_code=postal_code,
        subtotal=initial_amount_toman,
        shipping_cost=0,
        shipping_method_name="پیش‌فروش دلاری",
        final_total=initial_amount_toman,
        price_usd=price_usd,
    )
    OrderItem.objects.create(
        order=order,
        variant=variant,
        product_name_snapshot=variant.product.name,
        variant_name_snapshot=variant.name or None,
        sku_snapshot=variant.sku,
        unit_price=initial_amount_toman,
        quantity=1,
        final_price=initial_amount_toman,
    )
    UsdPayment.objects.create(
        order=order,
        amount_usd=initial_payment_usd,
        fx_rate_toman=initial_fx_rate_toman,
        amount_toman=initial_amount_toman,
        created_by=staff_user,
    )
    order_status.transition_to(order, "AWAITING_PAYMENT", user=staff_user, note="پیش‌فروش دلاری")
    order_status.transition_to(order, "PAYMENT_REVIEW", user=staff_user)
    order_status.transition_to(order, "PAID", user=staff_user, note="پیش‌فروش دلاری — پرداخت نقدی دریافت شد")
    order_status.sync_payment_status(
        order, "CONFIRMED" if initial_payment_usd >= price_usd else "PARTIALLY_PAID"
    )
    order.refresh_from_db()
    return order


@transaction.atomic
def admin_add_usd_payment(
    *, order: Order, staff_user, amount_usd: Decimal, fx_rate_toman: int, note: str = ""
) -> Order:
    """درخواست مدیر — قسط دلاری بعدی (مثلاً وقتی لپ‌تاپ رسید و نصفه‌ی دوم
    قیمت با نرخ همان روز تسویه می‌شود). فاکتور خودش با تغییر Order.updated_at
    دوباره از DB تازه رندر می‌شود."""
    from . import order_status

    if order.price_usd is None:
        raise CheckoutError("VALIDATION_ERROR", "این سفارش دلاری نیست.")
    if amount_usd <= 0 or fx_rate_toman <= 0:
        raise CheckoutError("VALIDATION_ERROR", "مبلغ و نرخ باید مثبت باشند.", field="amountUsd")

    paid_so_far = order.usd_payments.aggregate(total=Sum("amount_usd"))["total"] or Decimal("0")
    new_total_paid = paid_so_far + amount_usd
    if new_total_paid > order.price_usd:
        raise CheckoutError(
            "VALIDATION_ERROR", "مجموع پرداخت‌ها نمی‌تواند از قیمت کل دلاری بیشتر شود.", field="amountUsd"
        )

    amount_toman = round(amount_usd * fx_rate_toman)
    UsdPayment.objects.create(
        order=order, amount_usd=amount_usd, fx_rate_toman=fx_rate_toman, amount_toman=amount_toman,
        note=note.strip(), created_by=staff_user,
    )

    total_toman = order.usd_payments.aggregate(total=Sum("amount_toman"))["total"] or 0
    order.subtotal = total_toman
    order.final_total = total_toman
    order.save(update_fields=["subtotal", "final_total", "updated_at"])

    item = order.items.first()
    if item:
        item.unit_price = total_toman
        item.final_price = total_toman
        item.save(update_fields=["unit_price", "final_price"])

    order_status.sync_payment_status(order, "CONFIRMED" if new_total_paid >= order.price_usd else "PARTIALLY_PAID")
    return order


# ---------- ویرایش سفارش توسط ادمین (آدرس/جایگزینی قلم) ----------

# درخواست مدیر — دستمان روی اصلاح سفارش‌های پرداخت‌شده باز باشد، اما فقط تا
# قبل از SHIPPED: از آن به بعد موجودی واقعاً stock_out شده (نه فقط رزرو،
# order_status.py) و مرسوله احتمالاً فیزیکی دست حمل‌ونقل است، پس اصلاح
# آدرس/قلم دیگر «تصحیح قبل از ارسال» نیست، یک مرجوع/ارسال جدید لازم دارد.
EDITABLE_ORDER_STATUSES = {"PENDING", "AWAITING_PAYMENT", "PAYMENT_REVIEW", "PAID", "PROCESSING", "READY_TO_SHIP"}


@transaction.atomic
def admin_update_shipping_address(
    *,
    order: Order,
    recipient_name: str,
    mobile: str,
    province: str,
    city: str,
    address_line: str,
    postal_code: str | None,
) -> Order:
    """آدرس اشتباه‌ثبت‌شده روی سفارش پرداخت‌شده قابل اصلاح — فاکتور
    (apps.documents.invoice) با همین Order.save خودش stale می‌شود و دفعه‌ی
    بعد (پنل یا پنل مشتری) از روی DB تازه رندر می‌شود، کار اضافه‌ای لازم
    نیست."""
    if order.status not in EDITABLE_ORDER_STATUSES:
        raise CheckoutError("VALIDATION_ERROR", "آدرس این سفارش در وضعیت فعلی قابل ویرایش نیست.")
    if not recipient_name or not province or not city or not address_line:
        raise CheckoutError("VALIDATION_ERROR", "گیرنده، استان، شهر و نشانی الزامی‌اند.")

    order.shipping_recipient_name = recipient_name
    order.shipping_mobile = mobile
    order.shipping_province = province
    order.shipping_city = city
    order.shipping_address_line = address_line
    order.shipping_postal_code = postal_code
    order.save(
        update_fields=[
            "shipping_recipient_name", "shipping_mobile", "shipping_province",
            "shipping_city", "shipping_address_line", "shipping_postal_code", "updated_at",
        ]
    )
    return order


@transaction.atomic
def admin_replace_order_item(
    *,
    staff_user,
    order: Order,
    item: OrderItem,
    new_variant_id: int,
    quantity: int,
    unit_price: int | None,
    grade: str,
    battery_health_percent: int | None,
    battery_cycle_count: int | None,
    storage_health_percent: int | None,
) -> Order:
    """مشتری محصولی خریده که باید با محصول دیگری جایگزین شود (فاکتور هم
    درست شود). قبل از SHIPPED موجودی فقط رزرو است (order_status.py)، پس
    جایگزینی یعنی آزاد کردن رزرو واریانت قبلی + رزرو واریانت تازه — عیناً
    همان الگوی admin_create_order، نه stock_out/stock_in."""
    from apps.catalog.models import ProductVariant
    from apps.inventory.models import InsufficientStockError, Inventory
    from apps.public_api.cart_service import available_quantity_for

    if order.status not in EDITABLE_ORDER_STATUSES:
        raise CheckoutError("VALIDATION_ERROR", "اقلام این سفارش در وضعیت فعلی قابل ویرایش نیست.")
    if item.order_id != order.pk:
        raise CheckoutError("VALIDATION_ERROR", "این قلم به این سفارش تعلق ندارد.")
    if quantity < 1:
        raise CheckoutError("VALIDATION_ERROR", "تعداد باید حداقل ۱ باشد.", field="quantity")

    try:
        new_variant = ProductVariant.objects.select_related("product", "inventory").get(
            pk=new_variant_id, deleted_at__isnull=True, product__deleted_at__isnull=True
        )
    except ProductVariant.DoesNotExist:
        raise CheckoutError("VALIDATION_ERROR", "محصول جدید یافت نشد.", field="variantId")

    if unit_price is not None:
        if unit_price <= 0:
            raise CheckoutError("VALIDATION_ERROR", "قیمت واحد باید مثبت باشد.", field="unitPrice")
        price = unit_price
    else:
        price = live_price(new_variant)[0]

    old_variant = item.variant
    same_variant = bool(old_variant) and old_variant.pk == new_variant.pk

    # رزرو/آزادسازی موجودی — فقط تفاوت لازم را جابه‌جا می‌کند تا رزرو
    # واریانتی که شاید هم‌زمان در سفارش‌های دیگر هم رزرو شده بی‌دلیل دست نخورد.
    if same_variant:
        delta = quantity - item.quantity
        if delta > 0:
            available = available_quantity_for(new_variant)
            if delta > available:
                raise InsufficientStockCheckoutError([{"variantId": str(new_variant.id), "available": available}])
            Inventory.objects.reserve(new_variant, delta, reference=order.order_number, user=staff_user)
        elif delta < 0:
            Inventory.objects.release(new_variant, -delta, reference=order.order_number, user=staff_user)
    else:
        available = available_quantity_for(new_variant)
        if quantity > available:
            raise InsufficientStockCheckoutError([{"variantId": str(new_variant.id), "available": available}])
        try:
            Inventory.objects.reserve(new_variant, quantity, reference=order.order_number, user=staff_user)
        except InsufficientStockError:
            raise InsufficientStockCheckoutError(
                [{"variantId": str(new_variant.id), "available": available_quantity_for(new_variant)}]
            ) from None
        if old_variant:
            Inventory.objects.release(old_variant, item.quantity, reference=order.order_number, user=staff_user)

    item.variant = new_variant
    item.product_name_snapshot = new_variant.product.name
    item.variant_name_snapshot = new_variant.name or None
    item.sku_snapshot = new_variant.sku
    item.unit_price = price
    item.quantity = quantity
    item.final_price = price * quantity
    item.grade = grade
    item.battery_health_percent = battery_health_percent
    item.battery_cycle_count = battery_cycle_count
    item.storage_health_percent = storage_health_percent
    item.save()

    subtotal = sum(oi.final_price for oi in order.items.all())
    if order.discount_total > subtotal:
        raise CheckoutError(
            "VALIDATION_ERROR", "تخفیف فعلی سفارش از جمع جدید بیشتر است؛ ابتدا تخفیف را اصلاح کنید."
        )
    order.subtotal = subtotal
    order.final_total = subtotal - order.discount_total
    order.save(update_fields=["subtotal", "final_total", "updated_at"])
    return order


@transaction.atomic
def admin_add_order_discount_line(*, order: Order, label: str, amount: int) -> Order:
    """درخواست مدیر — مثلاً جایگزینی محصول همراه با تخفیف نقدی روی همان
    سفارش (مثل امیرحسین فهیم‌نیا: قلم ۲۰۱۷ با ۲۰۲۰ جایگزین شد + ۵۰۰هزار
    تومان تخفیف) — بدون این‌که ادمین مجبور شود سفارش را لغو و از نو دستی
    ثبت کند. همان قانون admin_create_order (برچسب الزامی، مبلغ مثبت، مجموع
    تخفیف‌ها از جمع جزء بیشتر نشود)."""
    from .models import OrderDiscountLine

    if order.status not in EDITABLE_ORDER_STATUSES:
        raise CheckoutError("VALIDATION_ERROR", "تخفیف این سفارش در وضعیت فعلی قابل ثبت نیست.")
    label = label.strip()
    if not label or amount <= 0:
        raise CheckoutError("VALIDATION_ERROR", "برچسب و مبلغ تخفیف الزامی‌اند.", field="amount")
    new_discount_total = order.discount_total + amount
    if new_discount_total > order.subtotal:
        raise CheckoutError("VALIDATION_ERROR", "مجموع تخفیف‌ها نمی‌تواند از جمع سفارش بیشتر باشد.", field="amount")

    OrderDiscountLine.objects.create(order=order, label=label, amount=amount)
    order.discount_total = new_discount_total
    order.final_total = order.subtotal - new_discount_total
    order.save(update_fields=["discount_total", "final_total", "updated_at"])
    return order


@transaction.atomic
def admin_remove_order_discount_line(*, order: Order, discount_line) -> Order:
    if order.status not in EDITABLE_ORDER_STATUSES:
        raise CheckoutError("VALIDATION_ERROR", "تخفیف این سفارش در وضعیت فعلی قابل حذف نیست.")
    if discount_line.order_id != order.pk:
        raise CheckoutError("VALIDATION_ERROR", "این ردیف تخفیف به این سفارش تعلق ندارد.")

    amount = discount_line.amount
    discount_line.delete()
    order.discount_total = order.discount_total - amount
    order.final_total = order.subtotal - order.discount_total
    order.save(update_fields=["discount_total", "final_total", "updated_at"])
    return order


# ---------- کارت‌به‌کارت (§۳) ----------

MAX_RECEIPT_SIZE_BYTES = 5 * 1024 * 1024  # ۵ مگابایت
ALLOWED_RECEIPT_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
_RECEIPT_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "application/pdf": ".pdf"}


def sniff_receipt_type(file) -> str | None:
    """G-03 — نوع واقعی از magic bytes (نه Content-Type ادعایی مرورگر)."""
    pos = file.tell() if hasattr(file, "tell") else 0
    head = file.read(16)
    file.seek(pos)
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def card_to_card_enabled() -> bool:
    """D-05 §۳ — «خالی = روش کارت‌به‌کارت غیرفعال». اطلاعات حساب مقصد
    (SiteSettings) را ادمین باید پر کند؛ مقدار واقعی اینجا گذاشته نمی‌شود."""
    from apps.settings.models import SiteSettings

    s = SiteSettings.load()
    return bool(s.card_to_card_active and s.card_to_card_holder_name and s.card_to_card_number and s.card_to_card_sheba)


@transaction.atomic
def upload_receipt(*, order: Order, user, file, amount: int) -> PaymentReceipt:
    if order.status != "AWAITING_PAYMENT":
        raise CheckoutError("ORDER_NOT_MODIFIABLE", "این سفارش در وضعیتی نیست که بتوان رسید بارگذاری کرد.")
    if file.size > MAX_RECEIPT_SIZE_BYTES:
        raise CheckoutError("UPLOAD_TOO_LARGE", "حجم فایل بیش از حد مجاز است.")
    kind = sniff_receipt_type(file)
    if kind is None:
        raise CheckoutError("UPLOAD_INVALID_TYPE", "نوع فایل مجاز نیست.")
    # نام کاربر دور ریخته می‌شود؛ فقط پسوندِ نوعِ واقعی (models._receipt_upload_path).
    file.name = f"receipt{_RECEIPT_EXT[kind]}"

    from . import payment_state

    # AUDIT-2 — رسید به Payment واریز مستقیمِ پرداخت‌نشده‌ی همین سفارش وصل می‌شود
    # (در پرداخت ترکیبی، همان سهم باقی‌مانده)؛ سفارش آنلاین‌محض رسید نمی‌پذیرد.
    payment = next(
        (p for p in payment_state.active_payments(order) if not p.is_online and p.status == "UNPAID"),
        None,
    )
    if payment is None:
        raise CheckoutError(
            "ORDER_NOT_MODIFIABLE", "برای این سفارش واریز مستقیمِ در انتظار پرداخت وجود ندارد."
        )
    receipt = PaymentReceipt.objects.create(payment=payment, user=user, file=file, amount=amount)
    payment.status = "RECEIPT_UPLOADED"
    payment.save(update_fields=["status", "updated_at"])
    payment_state.reconcile_order_payments(order, user=user)
    return receipt


@transaction.atomic
def approve_receipt(*, receipt: PaymentReceipt, admin_user) -> None:
    from . import payment_state

    receipt = PaymentReceipt.objects.select_for_update().select_related("payment__order").get(pk=receipt.pk)
    if receipt.status == "APPROVED":
        raise CheckoutError("PAYMENT_ALREADY_CONFIRMED", "پرداخت این سفارش قبلاً تأیید شده است.")
    receipt.status = "APPROVED"
    receipt.reviewed_by = admin_user
    receipt.reviewed_at = timezone.now()
    receipt.save(update_fields=["status", "reviewed_by", "reviewed_at"])
    # AUDIT-2 — فقط همین سهم واریز تأیید می‌شود؛ سفارش وقتی PAID است که همه‌ی
    # سهم‌ها (مثلاً آنلاینِ ترکیبی) هم تأیید شده باشند.
    payment_state.confirm_payment(receipt.payment, user=admin_user, note="رسید واریز تأیید شد")


@transaction.atomic
def reject_receipt(*, receipt: PaymentReceipt, admin_user, reason: str) -> None:
    from . import payment_state

    receipt.status = "REJECTED"
    receipt.reviewed_by = admin_user
    receipt.reviewed_at = timezone.now()
    receipt.rejection_reason = reason
    receipt.save(update_fields=["status", "reviewed_by", "reviewed_at", "rejection_reason"])

    payment = receipt.payment
    if payment.status != "CONFIRMED":
        payment.status = "UNPAID"
        payment.save(update_fields=["status", "updated_at"])
    payment_state.reconcile_order_payments(payment.order, user=admin_user, note=f"رسید رد شد: {reason}")


# ---------- درگاه (§۳) ----------


def initiate_payment(*, order: Order, provider_code: str) -> tuple[Payment, str]:
    """Creates/reuses the Payment row only after the gateway itself accepts
    the request — a failed request() call must never leave an orphan Payment
    with no reference behind it."""
    from apps.settings.models import ApiCredential

    from .providers import PAYMENT_PROVIDERS, PaymentProviderError, get_provider

    if order.status != "AWAITING_PAYMENT":
        raise CheckoutError("ORDER_NOT_MODIFIABLE", "این سفارش دیگر قابل پرداخت نیست.")

    provider_class = PAYMENT_PROVIDERS.get(provider_code)
    if not provider_class or not ApiCredential.objects.filter(
        service=provider_class.service, is_active=True
    ).exists():
        raise CheckoutError("GATEWAY_ERROR", "این درگاه در حال حاضر پیکربندی نشده است.", field="provider")

    try:
        provider = get_provider(provider_code)
    except PaymentProviderError as exc:
        raise CheckoutError("GATEWAY_ERROR", str(exc), field="provider") from exc

    callback_token = secrets.token_hex(16)
    callback_url = f"{django_settings.BACKEND_BASE_URL}/api/v1/payments/callback/{provider_code}"

    try:
        result = provider.request(order, callback_url)
    except PaymentProviderError as exc:
        raise CheckoutError("GATEWAY_ERROR", str(exc), field="provider") from exc

    payment = Payment.objects.create(
        order=order,
        method="GATEWAY",
        provider="BALEPAY" if provider_code == "BALEPAY" else "NONE",
        gateway=provider_code,
        amount=order.final_total,
        provider_ref=result.authority or callback_token,
        status="UNDER_REVIEW",
    )
    from . import payment_state

    payment_state.reconcile_order_payments(order)
    return payment, result.redirect_url


@transaction.atomic
def verify_payment(*, provider_code: str, provider_ref: str, amount: int, callback_data: dict) -> Payment:
    """Idempotent by construction: a Payment already CONFIRMED short-circuits
    before any network call — a duplicate/retried callback can never confirm
    an order twice."""
    from .providers import PaymentProviderError, get_provider

    try:
        payment = Payment.objects.select_for_update().get(gateway=provider_code, provider_ref=provider_ref)
    except Payment.DoesNotExist:
        raise CheckoutError("NOT_FOUND", "تراکنش یافت نشد.") from None

    if payment.status == "CONFIRMED":
        return payment

    if payment.amount != amount:
        raise CheckoutError("GATEWAY_AMOUNT_MISMATCH", "مبلغ پرداختی با مبلغ سفارش مطابقت ندارد.")

    try:
        provider = get_provider(provider_code)
        result = provider.verify(callback_data, payment)
    except PaymentProviderError as exc:
        payment.provider_payload = {"error": str(exc)}
        payment.save(update_fields=["provider_payload", "updated_at"])
        return payment

    if result.success:
        from . import payment_state

        payment.provider_payload = result.raw_response
        payment.save(update_fields=["provider_payload", "updated_at"])
        payment_state.confirm_payment(payment, provider_ref=result.ref_id or payment.provider_ref)
    else:
        payment.provider_payload = result.raw_response
        payment.save(update_fields=["provider_payload", "updated_at"])
    return payment
