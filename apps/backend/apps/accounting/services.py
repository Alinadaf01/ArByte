from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from .models import OrderItemCost, UsdWalletTransaction


class AccountingError(Exception):
    def __init__(self, message: str, field: str | None = None):
        self.message = message
        self.field = field
        super().__init__(message)


def wallet_balance_usd() -> Decimal:
    return UsdWalletTransaction.objects.aggregate(total=Sum("delta_usd"))["total"] or Decimal("0")


@transaction.atomic
def record_wallet_buy(*, staff_user, amount_usd: Decimal, amount_toman: int, note: str = "") -> UsdWalletTransaction:
    """خرید دلار از عواید تومانیِ فروش همین لحظه — موجودی کیف دلاری برای
    خرید بعدی از دبی بالا می‌رود."""
    if amount_usd <= 0:
        raise AccountingError("مبلغ دلار باید مثبت باشد.", field="amountUsd")
    if amount_toman <= 0:
        raise AccountingError("مبلغ تومان باید مثبت باشد.", field="amountToman")
    return UsdWalletTransaction.objects.create(
        type="BUY", delta_usd=amount_usd, amount_toman=amount_toman, note=note.strip(), created_by=staff_user
    )


@transaction.atomic
def record_wallet_spend(*, staff_user, amount_usd: Decimal, note: str = "") -> UsdWalletTransaction:
    """مصرف دلار از کیف (مثلاً پرداخت به تأمین‌کننده‌ی دبی) — مستقل از
    OrderItemCost؛ فقط جریان نقدی دلاری را دنبال می‌کند."""
    if amount_usd <= 0:
        raise AccountingError("مبلغ دلار باید مثبت باشد.", field="amountUsd")
    return UsdWalletTransaction.objects.create(type="SPEND", delta_usd=-amount_usd, note=note.strip(), created_by=staff_user)


@transaction.atomic
def record_wallet_adjustment(*, staff_user, delta_usd: Decimal, note: str) -> UsdWalletTransaction:
    if delta_usd == 0:
        raise AccountingError("مقدار اصلاحیه نمی‌تواند صفر باشد.", field="deltaUsd")
    if not note.strip():
        raise AccountingError("برای اصلاحیه‌ی دستی، توضیح الزامی است.", field="note")
    return UsdWalletTransaction.objects.create(type="ADJUST", delta_usd=delta_usd, note=note.strip(), created_by=staff_user)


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
