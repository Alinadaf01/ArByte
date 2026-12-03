from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from .models import WALLET_BUCKET_CHOICES, OrderItemCost, UsdItemSettlement, UsdWalletTransaction

_BUCKETS = [b for b, _ in WALLET_BUCKET_CHOICES]


class AccountingError(Exception):
    def __init__(self, message: str, field: str | None = None):
        self.message = message
        self.field = field
        super().__init__(message)


def _validate_bucket(bucket: str) -> str:
    if bucket not in _BUCKETS:
        raise AccountingError("کیف پول نامعتبر است.", field="bucket")
    return bucket


def wallet_balance_usd() -> Decimal:
    """مجموع کل سه کیف پول — برای نمای کلی («کیف پول کلی دلاری»)."""
    return UsdWalletTransaction.objects.aggregate(total=Sum("delta_usd"))["total"] or Decimal("0")


def wallet_balances_by_bucket() -> dict[str, Decimal]:
    rows = UsdWalletTransaction.objects.values("bucket").annotate(total=Sum("delta_usd"))
    result = {b: Decimal("0") for b in _BUCKETS}
    for row in rows:
        result[row["bucket"]] = row["total"] or Decimal("0")
    return result


@transaction.atomic
def record_wallet_buy(
    *, staff_user, amount_usd: Decimal, amount_toman: int, bucket: str = "PRINCIPAL", note: str = ""
) -> UsdWalletTransaction:
    """خرید دلار از عواید تومانیِ فروش همین لحظه — موجودی کیف دلاری برای
    خرید بعدی از دبی بالا می‌رود."""
    _validate_bucket(bucket)
    if amount_usd <= 0:
        raise AccountingError("مبلغ دلار باید مثبت باشد.", field="amountUsd")
    if amount_toman <= 0:
        raise AccountingError("مبلغ تومان باید مثبت باشد.", field="amountToman")
    return UsdWalletTransaction.objects.create(
        type="BUY", bucket=bucket, delta_usd=amount_usd, amount_toman=amount_toman, note=note.strip(), created_by=staff_user
    )


@transaction.atomic
def record_wallet_spend(*, staff_user, amount_usd: Decimal, bucket: str = "PRINCIPAL", note: str = "") -> UsdWalletTransaction:
    """مصرف دلار از کیف (مثلاً پرداخت به تأمین‌کننده‌ی دبی) — مستقل از
    OrderItemCost؛ فقط جریان نقدی دلاری را دنبال می‌کند."""
    _validate_bucket(bucket)
    if amount_usd <= 0:
        raise AccountingError("مبلغ دلار باید مثبت باشد.", field="amountUsd")
    return UsdWalletTransaction.objects.create(
        type="SPEND", bucket=bucket, delta_usd=-amount_usd, note=note.strip(), created_by=staff_user
    )


@transaction.atomic
def record_wallet_adjustment(*, staff_user, delta_usd: Decimal, bucket: str = "PRINCIPAL", note: str) -> UsdWalletTransaction:
    _validate_bucket(bucket)
    if delta_usd == 0:
        raise AccountingError("مقدار اصلاحیه نمی‌تواند صفر باشد.", field="deltaUsd")
    if not note.strip():
        raise AccountingError("برای اصلاحیه‌ی دستی، توضیح الزامی است.", field="note")
    return UsdWalletTransaction.objects.create(
        type="ADJUST", bucket=bucket, delta_usd=delta_usd, note=note.strip(), created_by=staff_user
    )


@transaction.atomic
def settle_usd_item(
    *,
    staff_user,
    order_item,
    purchase_price_usd: Decimal,
    sale_price_usd: Decimal,
    exchanger_total_usd: Decimal,
    exchanger_rate_toman: int,
    note: str = "",
) -> UsdItemSettlement:
    """درخواست مدیر (اصلاح حسابداری) — کالاهای دلاری (خرید دبی): جایگزین
    OrderItemCost برای این قلم، چون سود این‌ها هیچ‌وقت نباید تومانی وارد
    گزارش شود. سه عدد دستی؛ سیستم فقط تفریق می‌کند (سود = فروش‑خرید،
    باقیمانده‌ی خرد = کل‌خریداری‌شده‌ی صراف‑فروش) و نتیجه را بین سه کیف
    پول دلاری می‌پاشد. یک قلم یا OrderItemCost تومانی دارد یا این تسویه‌ی
    دلاری را — هرگز هر دو، وگرنه هم در گزارش تومانی هم در گزارش دلاری سود
    نشان داده می‌شود."""
    if hasattr(order_item, "cost"):
        raise AccountingError(
            "این قلم قبلاً بهای تمام‌شده‌ی تومانی دارد؛ یا تومانی یا دلاری، هر دو نمی‌شود.", field="orderItem"
        )
    if purchase_price_usd <= 0:
        raise AccountingError("قیمت خرید باید مثبت باشد.", field="purchasePriceUsd")
    if sale_price_usd <= 0:
        raise AccountingError("قیمت فروش دلاری باید مثبت باشد.", field="salePriceUsd")
    if exchanger_total_usd <= 0:
        raise AccountingError("مبلغ خریداری‌شده از صراف باید مثبت باشد.", field="exchangerTotalUsd")
    if not exchanger_rate_toman or exchanger_rate_toman <= 0:
        raise AccountingError("نرخ تبدیل صراف باید مثبت باشد.", field="exchangerRateToman")

    settlement = UsdItemSettlement.objects.filter(order_item=order_item).first()
    if settlement is None:
        settlement = UsdItemSettlement(order_item=order_item, created_by=staff_user)
    settlement.purchase_price_usd = purchase_price_usd
    settlement.sale_price_usd = sale_price_usd
    settlement.exchanger_total_usd = exchanger_total_usd
    settlement.exchanger_rate_toman = exchanger_rate_toman
    settlement.note = note.strip()
    settlement.save()

    # ردیف‌های کیف پولِ قبلی همین تسویه (اگر ویرایش است) حذف و دوباره ساخته
    # می‌شوند تا موجودی کیف‌ها دوبار حساب نشود.
    settlement.wallet_entries.all().delete()
    profit = settlement.profit_usd
    leftover = settlement.leftover_usd
    splits = [
        ("PRINCIPAL", purchase_price_usd, f"اصل سرمایه‌ی قلم #{order_item.id}"),
        ("PROFIT", profit, f"سود دلاری قلم #{order_item.id}"),
        ("CHANGE", leftover, f"باقیمانده‌ی خرد قلم #{order_item.id}"),
    ]
    for bucket, delta, auto_note in splits:
        UsdWalletTransaction.objects.create(
            type="BUY",
            bucket=bucket,
            delta_usd=delta,
            amount_toman=round(delta * exchanger_rate_toman),
            note=auto_note,
            source_settlement=settlement,
            created_by=staff_user,
        )
    return settlement


@transaction.atomic
def set_order_item_cost(
    *,
    staff_user,
    order_item,
    currency: str,
    cost_usd=None,
    shipping_cost_usd=None,
    fx_rate_toman: int | None = None,
    cost_toman: int | None = None,
    supplier_note: str = "",
) -> OrderItemCost:
    """درخواست مدیر — بهای تمام‌شده‌ی این قلم، برای سود دقیق سفارش. مستقل
    از کیف دلاری (آن فقط موجودی نقدی دلار است، نه بهای تمام‌شده‌ی یک قلم)."""
    if currency not in ("USD", "TOMAN"):
        raise AccountingError("نوع ارز هزینه نامعتبر است.", field="currency")
    if hasattr(order_item, "usd_settlement"):
        raise AccountingError(
            "این قلم قبلاً تسویه‌ی دلاری دارد؛ یا تومانی یا دلاری، هر دو نمی‌شود.", field="orderItem"
        )

    cost, _ = OrderItemCost.objects.get_or_create(
        order_item=order_item, defaults={"currency": currency, "created_by": staff_user}
    )
    cost.currency = currency
    if currency == "USD":
        if not cost_usd or cost_usd <= 0:
            raise AccountingError("هزینه‌ی دلاری باید مثبت باشد.", field="costUsd")
        if not fx_rate_toman or fx_rate_toman <= 0:
            raise AccountingError("نرخ تبدیل باید مثبت باشد.", field="fxRateToman")
        cost.cost_usd = cost_usd
        cost.shipping_cost_usd = shipping_cost_usd or 0
        cost.fx_rate_toman = fx_rate_toman
        cost.cost_toman = None
    else:
        if not cost_toman or cost_toman <= 0:
            raise AccountingError("هزینه‌ی تومانی باید مثبت باشد.", field="costToman")
        cost.cost_toman = cost_toman
        cost.cost_usd = None
        cost.shipping_cost_usd = None
        cost.fx_rate_toman = None
    cost.supplier_note = supplier_note.strip()
    cost.save()
    return cost


# نام ماه‌های شمسی — عیناً apps.documents.persian.PERSIAN_MONTHS (یک منبع).
def _persian_months() -> list[str]:
    from apps.documents.persian import PERSIAN_MONTHS

    return PERSIAN_MONTHS


def monthly_profit_report() -> list[dict]:
    """درخواست مدیر — گزارش ماهانه‌ی سود، سینک با سفارش‌های واقعی: فقط
    سفارش‌های پرداخت‌شده (paid_at) و اقلامی که بهای تمام‌شده برایشان ثبت
    شده، بر اساس ماه شمسیِ پرداخت گروه‌بندی می‌شوند. سفارش لغوشده حذف است."""
    import jdatetime

    from apps.orders.models import OrderItem

    items = (
        OrderItem.objects.filter(cost__isnull=False, order__paid_at__isnull=False)
        .exclude(order__status="CANCELLED")
        .select_related("cost", "order")
    )

    buckets: dict[tuple[int, int], dict] = defaultdict(lambda: {"revenue": 0, "cost": 0, "order_ids": set()})
    for item in items:
        j = jdatetime.date.fromgregorian(date=item.order.paid_at.date())
        key = (j.year, j.month)
        buckets[key]["revenue"] += item.final_price
        buckets[key]["cost"] += item.cost.total_cost_toman
        buckets[key]["order_ids"].add(item.order_id)

    months = _persian_months()
    rows = []
    for (year, month), bucket in sorted(buckets.items(), reverse=True):
        revenue, cost = bucket["revenue"], bucket["cost"]
        profit = revenue - cost
        margin_percent = round(profit / revenue * 100, 1) if revenue else 0
        rows.append(
            {
                "year": year,
                "month": month,
                "month_label": f"{months[month - 1]} {year}",
                "revenue_toman": revenue,
                "cost_toman": cost,
                "profit_toman": profit,
                "margin_percent": margin_percent,
                "order_count": len(bucket["order_ids"]),
            }
        )
    return rows


def monthly_usd_profit_report() -> list[dict]:
    """درخواست مدیر (اصلاح حسابداری) — همتای دلاریِ monthly_profit_report،
    کاملاً جدا: کالاهایی که با UsdItemSettlement تسویه شده‌اند، هرگز وارد
    گزارش تومانی بالا نمی‌شوند (چون cost آن‌ها خالی می‌ماند) و سودشان فقط
    اینجا، به دلار، گزارش می‌شود — بدون تبدیل به تومان، دقیقاً طبق درخواست
    مدیر که نرخ لحظه‌ی گزارش با نرخ لحظه‌ی فروش قاطی نشود."""
    import jdatetime

    from apps.orders.models import OrderItem

    items = (
        OrderItem.objects.filter(usd_settlement__isnull=False, order__paid_at__isnull=False)
        .exclude(order__status="CANCELLED")
        .select_related("usd_settlement", "order")
    )

    buckets: dict[tuple[int, int], dict] = defaultdict(
        lambda: {"sale_usd": Decimal("0"), "cost_usd": Decimal("0"), "profit_usd": Decimal("0"), "leftover_usd": Decimal("0"), "order_ids": set()}
    )
    for item in items:
        j = jdatetime.date.fromgregorian(date=item.order.paid_at.date())
        key = (j.year, j.month)
        s = item.usd_settlement
        buckets[key]["sale_usd"] += s.sale_price_usd
        buckets[key]["cost_usd"] += s.purchase_price_usd
        buckets[key]["profit_usd"] += s.profit_usd
        buckets[key]["leftover_usd"] += s.leftover_usd
        buckets[key]["order_ids"].add(item.order_id)

    months = _persian_months()
    rows = []
    for (year, month), bucket in sorted(buckets.items(), reverse=True):
        sale, cost, profit = bucket["sale_usd"], bucket["cost_usd"], bucket["profit_usd"]
        margin_percent = round(profit / sale * 100, 1) if sale else 0
        rows.append(
            {
                "year": year,
                "month": month,
                "month_label": f"{months[month - 1]} {year}",
                "sale_usd": sale,
                "cost_usd": cost,
                "profit_usd": profit,
                "leftover_usd": bucket["leftover_usd"],
                "margin_percent": margin_percent,
                "order_count": len(bucket["order_ids"]),
            }
        )
    return rows
