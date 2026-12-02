from .arbyte_context import arbyte_base_context
from .arbyte_formatting import amount_in_words_fa, format_jalali_date_fa, format_toman_fa
from .pdf import render_pdf


def build_proforma_invoice_context(proforma) -> dict:
    """درخواست مدیر — پیش‌فاکتور برای مشتری شرکتی: فقط PDF، سفارش واقعی
    ساخته نمی‌شود. همان هویت بصری اسناد آربایت، ولی برچسب سند «پیش‌فاکتور»
    و بدون بخش پرداخت/ارسال (که هنوز معنا ندارند)."""
    doc_date = format_jalali_date_fa(proforma.created_at)
    ctx = arbyte_base_context(doc_title="پیش‌فاکتور فروش", doc_number=proforma.number, doc_date=doc_date)
    subtotal = proforma.subtotal
    ctx.update(
        {
            "buyer_company_name": proforma.company_name,
            "buyer_national_id": proforma.company_national_id,
            "buyer_economic_code": proforma.company_economic_code,
            "buyer_registration_number": proforma.company_registration_number,
            "contact_name": proforma.contact_name,
            "contact_phone": proforma.contact_phone,
            "contact_address": proforma.contact_address,
            "items": [
                {
                    "name": item.product_name,
                    "sku": item.sku,
                    "quantity": item.quantity,
                    "unit_price": format_toman_fa(item.unit_price),
                    "subtotal": format_toman_fa(item.final_price),
                }
                for item in proforma.items.all()
            ],
            "total": format_toman_fa(subtotal),
            "total_in_words": amount_in_words_fa(subtotal),
            "valid_until": format_jalali_date_fa(proforma.valid_until) if proforma.valid_until else "",
            "note": proforma.note,
        }
    )
    return ctx


def render_proforma_invoice_pdf(proforma) -> bytes:
    context = build_proforma_invoice_context(proforma)
    return render_pdf("arbyte/proforma_invoice.html", context, margin="12mm", footer_html="")
