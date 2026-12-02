from django.core.files.base import ContentFile
from django.utils import timezone

from apps.orders.models import Order

from .arbyte_context import arbyte_base_context
from .arbyte_formatting import (
    amount_in_words_fa,
    format_jalali_date_fa,
    format_toman_fa,
    format_usd_fa,
    to_persian_digits,
)
from .pdf import arbyte_footer_template, render_pdf


def _payment_method_display(payment) -> str:
    """«درگاه (زرین‌پال)» / «کارت‌به‌کارت» — از snapshot خود Payment."""
    if not payment:
        return ""
    label = payment.get_method_display()
    return f"{label} ({payment.get_gateway_display()})" if payment.gateway else label


def _item_condition_line(item) -> str:
    """درخواست مدیر — سفارش دستی: وضعیت واقعی همین واحد (نه نمونه‌ی کلی
    محصول) زیر عنوان ردیف فاکتور، ریز و فشرده، تا ارزش واقعی برای مشتری
    روشن باشد (مثلاً چرا این واحد گران‌تر از قیمت معمول فروخته شده)."""
    parts = []
    if item.grade:
        parts.append(f"گرید {item.grade}")
    if item.battery_health_percent is not None:
        parts.append(f"سلامت باتری {item.battery_health_percent}٪")
    if item.battery_cycle_count is not None:
        parts.append(f"سایکل باتری {item.battery_cycle_count}")
    if item.storage_health_percent is not None:
        parts.append(f"سلامت هارد {item.storage_health_percent}٪")
    return " · ".join(parts)


def build_invoice_context(order: Order) -> dict:
    """E-04 §۱ — بازسازی با هویت آربایت (فونت Estedad، ارقام فارسی، پالت
    برند). فروشنده از SiteSettings؛ خریدار شخصی یا حقوقی (E-02 §۴ فیلدهای
    invoice_type/company_name/...). اقلام از snapshot سفارش، نه قیمت فعلی
    محصول (که می‌تواند از زمان خرید عوض شده باشد)."""
    successful_payment = order.payments.filter(status="CONFIRMED").order_by("-updated_at").first()
    invoice_date = format_jalali_date_fa(order.paid_at or order.created_at)
    shipment = getattr(order, "shipment", None)

    ctx = arbyte_base_context(doc_title="فاکتور فروش", doc_number=order.order_number, doc_date=invoice_date)
    ctx.update(
        {
            "order": order,
            "invoice_date": invoice_date,
            "is_corporate": order.invoice_type == "CORPORATE",
            "buyer_name": order.shipping_recipient_name,
            "buyer_phone": order.shipping_mobile,
            "buyer_company_name": order.company_name,
            "buyer_national_id": order.national_id,
            "buyer_economic_code": order.economic_code,
            "buyer_registration_number": order.registration_number,
            # E-04 §۰ — ویرگول فارسی «،» برای متن نمایشی، نه لاتین (سند
            # PDF لایه‌ی نمایش است، برخلاف order_views.py's پاسخ API خام).
            "shipping_address_line": "، ".join(
                part for part in [order.shipping_province, order.shipping_city, order.shipping_address_line] if part
            ),
            "postal_code": order.shipping_postal_code or "",
            "items": [
                {
                    "name": item.product_name_snapshot,
                    "variant_label": item.variant_name_snapshot,
                    "sku": item.sku_snapshot,
                    "quantity": item.quantity,
                    "unit_price": format_toman_fa(item.unit_price),
                    "discount": format_toman_fa(item.discount) if item.discount else "",
                    "subtotal": format_toman_fa(item.final_price),
                    "condition_line": _item_condition_line(item),
                }
                for item in order.items.all()
            ],
            "subtotal": format_toman_fa(order.subtotal),
            "discount_total": format_toman_fa(order.discount_total) if order.discount_total else "",
            # درخواست مدیر — سفارش دستی می‌تواند چند تخفیف برچسب‌دار داشته
            # باشد («تخفیف بابت کیف اشانتیون»، «تخفیف نقدی»)؛ اگر این ردیف‌ها
            # باشند، تک‌خطی discount_total بالا در تمپلیت جایشان را می‌دهد —
            # سفارش‌های قدیمی‌تر (فقط کوپن) این ردیف‌ها را ندارند، همان خط قبلی می‌ماند.
            "discount_lines": [
                {"label": line.label, "amount": format_toman_fa(line.amount)} for line in order.discount_lines.all()
            ],
            "shipping_cost": format_toman_fa(order.shipping_cost) if order.shipping_cost else "",
            "total": format_toman_fa(order.final_total),
            "total_in_words": amount_in_words_fa(order.final_total),
            "payment": successful_payment,
            "payment_method_display": _payment_method_display(successful_payment),
            "payment_ref_id": successful_payment.provider_ref if successful_payment else "",
            "tracking_code": shipment.tracking_number if shipment else "",
            "shipping_method_name": order.shipping_method_name,
        }
    )
    if order.price_usd is not None:
        # درخواست مدیر — پیش‌فروش دلاری: قیمت توافقی و قسط‌های دریافت‌شده
        # هرکدام با نرخ لحظه‌ی خودشان، چون ریت دلار موقع رسیدن بار معلوم نیست.
        ctx.update(
            {
                "price_usd_fa": format_usd_fa(order.price_usd),
                "usd_payments": [
                    {
                        "date": format_jalali_date_fa(p.created_at),
                        "amount_usd_fa": format_usd_fa(p.amount_usd),
                        "fx_rate_fa": to_persian_digits(f"{p.fx_rate_toman:,}".replace(",", "٬")),
                        "amount_toman_fa": format_toman_fa(p.amount_toman),
                        "note": p.note,
                    }
                    for p in order.usd_payments.all()
                ],
                "usd_paid_total_fa": format_usd_fa(order.usd_paid_total),
                "usd_outstanding_fa": format_usd_fa(order.usd_outstanding),
                "usd_settled": order.usd_settled,
            }
        )
    return ctx


def get_invoice_pdf(order: Order, *, generated_by_name: str = "") -> bytes:
    """`generated_by_name` دیگر در سند نمایش داده نمی‌شود (فاکتور آربایت
    خودکار است، نه «تهیه‌شده توسط»ی گزارش‌های ادمین وایب) -- پارامتر فقط
    برای سازگاری با فراخوان‌های موجود (admin_api) نگه داشته شده.

    کش روی Order.invoice_pdf -- فقط بار اول یا اگر سفارش بعد از آخرین
    تولید تغییر کرده باشد دوباره رندر می‌شود (E-04 §۱: «کش شود، با تغییر
    سفارش باطل شود»)."""
    is_stale = (
        not order.invoice_pdf
        or not order.invoice_pdf_generated_at
        or order.invoice_pdf_generated_at < order.updated_at
    )
    if not is_stale:
        order.invoice_pdf.open("rb")
        try:
            return order.invoice_pdf.read()
        finally:
            order.invoice_pdf.close()

    context = build_invoice_context(order)
    pdf_bytes = render_pdf(
        "arbyte/invoice.html",
        context,
        margin="12mm",
        footer_html=arbyte_footer_template(generated_at=context["generated_at"]),
    )
    order.invoice_pdf.save(f"{order.order_number}.pdf", ContentFile(pdf_bytes), save=False)
    order.invoice_pdf_generated_at = timezone.now()
    order.save(update_fields=["invoice_pdf", "invoice_pdf_generated_at"])
    return pdf_bytes
