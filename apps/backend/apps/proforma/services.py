from django.db import transaction

from .models import ProformaInvoice, ProformaInvoiceItem


class ProformaError(Exception):
    def __init__(self, message: str, field: str | None = None):
        self.message = message
        self.field = field
        super().__init__(message)


def _clean_items(items: list[dict]) -> list[dict]:
    from apps.catalog.models import ProductVariant

    if not items:
        raise ProformaError("حداقل یک قلم لازم است.", field="items")
    clean = []
    for row in items:
        variant_id = row.get("variant_id")
        variant = None
        product_name = str(row.get("product_name") or "").strip()
        sku = str(row.get("sku") or "").strip()
        if variant_id:
            try:
                variant = ProductVariant.objects.select_related("product").get(pk=variant_id)
            except ProductVariant.DoesNotExist:
                raise ProformaError("محصول انتخاب‌شده یافت نشد.", field="items") from None
            if not product_name:
                product_name = variant.product.name
            if not sku:
                sku = variant.sku
        if not product_name:
            raise ProformaError("نام محصول برای هر قلم الزامی است.", field="items")
        try:
            unit_price = int(row.get("unit_price") or 0)
            quantity = int(row.get("quantity") or 1)
        except (TypeError, ValueError):
            raise ProformaError("قیمت و تعداد باید عدد باشند.", field="items") from None
        if unit_price <= 0 or quantity <= 0:
            raise ProformaError("قیمت و تعداد باید مثبت باشند.", field="items")
        clean.append(
            {"variant": variant, "product_name": product_name, "sku": sku, "unit_price": unit_price, "quantity": quantity}
        )
    return clean


@transaction.atomic
def create_proforma(
    *,
    staff_user,
    company_name: str,
    company_national_id: str = "",
    company_economic_code: str = "",
    company_registration_number: str = "",
    contact_name: str = "",
    contact_phone: str = "",
    contact_address: str = "",
    note: str = "",
    valid_until=None,
    items: list[dict],
) -> ProformaInvoice:
    if not company_name.strip():
        raise ProformaError("نام شرکت الزامی است.", field="companyName")
    clean_items = _clean_items(items)

    proforma = ProformaInvoice.objects.create(
        company_name=company_name.strip(),
        company_national_id=company_national_id.strip(),
        company_economic_code=company_economic_code.strip(),
        company_registration_number=company_registration_number.strip(),
        contact_name=contact_name.strip(),
        contact_phone=contact_phone.strip(),
        contact_address=contact_address.strip(),
        note=note.strip(),
        valid_until=valid_until,
        created_by=staff_user,
    )
    for item in clean_items:
        ProformaInvoiceItem.objects.create(proforma=proforma, **item)
    return proforma


@transaction.atomic
def update_proforma(*, proforma: ProformaInvoice, items: list[dict] | None = None, **fields) -> ProformaInvoice:
    if proforma.status == "CONVERTED":
        raise ProformaError("پیش‌فاکتورِ تبدیل‌شده به سفارش دیگر قابل ویرایش نیست.")

    for key, value in fields.items():
        setattr(proforma, key, value.strip() if isinstance(value, str) else value)
    if not proforma.company_name.strip():
        raise ProformaError("نام شرکت الزامی است.", field="companyName")
    proforma.save()

    if items is not None:
        clean_items = _clean_items(items)
        proforma.items.all().delete()
        for item in clean_items:
            ProformaInvoiceItem.objects.create(proforma=proforma, **item)
    return proforma


@transaction.atomic
def convert_proforma_to_order(
    *,
    proforma: ProformaInvoice,
    staff_user,
    mobile: str,
    recipient_name: str,
    province: str,
    city: str,
    address_line: str,
    postal_code: str | None,
):
    """درخواست مدیر — مشتری شرکتی پیش‌فاکتور را پذیرفت؛ همان اقلام به یک
    سفارش واقعی (فاکتور حقوقی) تبدیل می‌شود، بدون نیاز به ثبت دستی دوباره."""
    from apps.orders import services as order_services
    from apps.users.models import User, phone_validator

    if proforma.status == "CONVERTED":
        raise ProformaError("این پیش‌فاکتور قبلاً به سفارش تبدیل شده است.")

    items = list(proforma.items.all())
    missing = [item.product_name for item in items if item.variant_id is None]
    if missing:
        raise ProformaError(
            f"برای تبدیل به سفارش، این اقلام باید به محصول کاتالوگ وصل باشند: {'، '.join(missing)}", field="items"
        )
    if not recipient_name.strip() or not province.strip() or not city.strip() or not address_line.strip():
        raise ProformaError("گیرنده، استان، شهر و نشانی الزامی‌اند.")
    try:
        phone_validator(mobile)
    except Exception:
        raise ProformaError("شماره موبایل نامعتبر است.", field="mobile") from None

    customer_user, _ = User.objects.get_or_create(
        phone=mobile, defaults={"is_verified": True, "first_name": recipient_name}
    )
    order_items = [{"variant_id": item.variant_id, "quantity": item.quantity, "unit_price": item.unit_price} for item in items]
    order = order_services.admin_create_order(
        staff_user=staff_user,
        customer_user=customer_user,
        recipient_name=recipient_name.strip(),
        recipient_phone=mobile,
        province=province.strip(),
        city=city.strip(),
        address_line=address_line.strip(),
        postal_code=postal_code,
        items=order_items,
        payment_plan="BANK_TRANSFER",
        mark_paid=False,
    )
    order.invoice_type = "CORPORATE"
    order.company_name = proforma.company_name
    order.national_id = proforma.company_national_id or None
    order.economic_code = proforma.company_economic_code or None
    order.registration_number = proforma.company_registration_number or None
    order.save(
        update_fields=["invoice_type", "company_name", "national_id", "economic_code", "registration_number", "updated_at"]
    )

    proforma.status = "CONVERTED"
    proforma.converted_order = order
    proforma.save(update_fields=["status", "converted_order", "updated_at"])
    return order
