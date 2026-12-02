import django_filters
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.generics import ListCreateAPIView, RetrieveUpdateDestroyAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.orders import payment_state
from apps.orders.services import CheckoutError, InsufficientStockCheckoutError
from apps.proforma import services as proforma_services
from apps.proforma.models import ProformaInvoice
from apps.proforma.services import ProformaError
from apps.users.models import phone_validator

from .activity import log_admin_action
from .permissions import require_section


class AdminProformaItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    variant = serializers.IntegerField(source="variant_id", allow_null=True)
    product_name = serializers.CharField()
    sku = serializers.CharField()
    unit_price = serializers.IntegerField()
    quantity = serializers.IntegerField()
    final_price = serializers.IntegerField()


class AdminProformaSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    items = AdminProformaItemSerializer(many=True, read_only=True)
    subtotal = serializers.SerializerMethodField()
    converted_order_id = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = ProformaInvoice
        fields = [
            "id", "number", "company_name", "company_national_id", "company_economic_code",
            "company_registration_number", "contact_name", "contact_phone", "contact_address",
            "note", "valid_until", "status", "status_display", "converted_order_id", "items", "subtotal",
            "created_at", "updated_at",
        ]

    def get_id(self, obj: ProformaInvoice) -> str:
        return str(obj.pk)

    def get_subtotal(self, obj: ProformaInvoice) -> int:
        return obj.subtotal

    def get_converted_order_id(self, obj: ProformaInvoice) -> str | None:
        return str(obj.converted_order_id) if obj.converted_order_id else None


class AdminProformaFilter(django_filters.FilterSet):
    search = django_filters.CharFilter(method="filter_search")
    status = django_filters.CharFilter(field_name="status")

    class Meta:
        model = ProformaInvoice
        fields = []

    def filter_search(self, queryset, name, value):
        from django.db.models import Q

        value = value.strip()
        if not value:
            return queryset
        return queryset.filter(Q(number__icontains=value) | Q(company_name__icontains=value))


def _parse_items(data) -> list[dict]:
    raw_items = data.get("items") or []
    if not isinstance(raw_items, list):
        raise ProformaError("فهرست اقلام نامعتبر است.", field="items")
    return [
        {
            "variant_id": row.get("variant_id") or None,
            "product_name": row.get("product_name"),
            "sku": row.get("sku"),
            "unit_price": row.get("unit_price"),
            "quantity": row.get("quantity"),
        }
        for row in raw_items
    ]


class AdminProformaListCreateView(ListCreateAPIView):
    permission_classes = [require_section("orders", action="edit")]
    serializer_class = AdminProformaSerializer
    filterset_class = AdminProformaFilter
    queryset = ProformaInvoice.objects.prefetch_related("items")

    def create(self, request, *args, **kwargs):
        data = request.data
        try:
            proforma = proforma_services.create_proforma(
                staff_user=request.user,
                company_name=str(data.get("company_name", "") or ""),
                company_national_id=str(data.get("company_national_id", "") or ""),
                company_economic_code=str(data.get("company_economic_code", "") or ""),
                company_registration_number=str(data.get("company_registration_number", "") or ""),
                contact_name=str(data.get("contact_name", "") or ""),
                contact_phone=str(data.get("contact_phone", "") or ""),
                contact_address=str(data.get("contact_address", "") or ""),
                note=str(data.get("note", "") or ""),
                valid_until=data.get("valid_until") or None,
                items=_parse_items(data),
            )
        except ProformaError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(user=request.user, action="create_proforma", model_name="ProformaInvoice", object_id=proforma.pk)
        return Response(self.get_serializer(proforma).data, status=status.HTTP_201_CREATED)


class AdminProformaDetailView(RetrieveUpdateDestroyAPIView):
    permission_classes = [require_section("orders", action="edit")]
    serializer_class = AdminProformaSerializer
    queryset = ProformaInvoice.objects.prefetch_related("items")

    def update(self, request, *args, **kwargs):
        proforma = self.get_object()
        data = request.data
        try:
            items = _parse_items(data) if "items" in data else None
            fields = {}
            for key in (
                "company_name", "company_national_id", "company_economic_code", "company_registration_number",
                "contact_name", "contact_phone", "contact_address", "note",
            ):
                if key in data:
                    fields[key] = str(data.get(key) or "")
            if "valid_until" in data:
                fields["valid_until"] = data.get("valid_until") or None
            proforma_services.update_proforma(proforma=proforma, items=items, **fields)
        except ProformaError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(user=request.user, action="update_proforma", model_name="ProformaInvoice", object_id=proforma.pk)
        proforma.refresh_from_db()
        return Response(self.get_serializer(proforma).data)

    def destroy(self, request, *args, **kwargs):
        proforma = self.get_object()
        if proforma.status == "CONVERTED":
            return Response(
                {"detail": "پیش‌فاکتورِ تبدیل‌شده به سفارش قابل حذف نیست."}, status=status.HTTP_400_BAD_REQUEST
            )
        log_admin_action(user=request.user, action="delete_proforma", model_name="ProformaInvoice", object_id=proforma.pk)
        return super().destroy(request, *args, **kwargs)


class AdminProformaPdfView(APIView):
    permission_classes = [require_section("orders")]

    def get(self, request, pk):
        from apps.documents.proforma_invoice import render_proforma_invoice_pdf
        from apps.documents.responses import pdf_filename, pdf_response

        proforma = get_object_or_404(ProformaInvoice.objects.prefetch_related("items"), pk=pk)
        pdf_bytes = render_proforma_invoice_pdf(proforma)
        return pdf_response(pdf_bytes, pdf_filename(f"proforma-{proforma.number}"))


class AdminProformaConvertView(APIView):
    """درخواست مدیر — مشتری شرکتی پیش‌فاکتور را پذیرفت؛ تبدیل به سفارش واقعی
    (فاکتور حقوقی) و انتقال به بخش سفارش‌ها."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        proforma = get_object_or_404(ProformaInvoice.objects.prefetch_related("items"), pk=pk)
        data = request.data
        mobile = str(data.get("mobile", "") or "").strip()
        try:
            phone_validator(mobile)
        except Exception:
            return Response({"detail": "شماره موبایل نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            order = proforma_services.convert_proforma_to_order(
                proforma=proforma,
                staff_user=request.user,
                mobile=mobile,
                recipient_name=str(data.get("recipient_name", "") or ""),
                province=str(data.get("shipping_province", "") or ""),
                city=str(data.get("shipping_city", "") or ""),
                address_line=str(data.get("shipping_address_line", "") or ""),
                postal_code=data.get("shipping_postal_code") or None,
            )
        except InsufficientStockCheckoutError as exc:
            return Response(
                {"detail": "موجودی برخی اقلام کافی نیست.", "shortages": exc.shortages}, status=status.HTTP_409_CONFLICT
            )
        except (ProformaError, CheckoutError) as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)
        except payment_state.PaymentPlanError as exc:
            return Response({"detail": exc.message}, status=exc.status)

        log_admin_action(
            user=request.user, action="convert_proforma", model_name="ProformaInvoice", object_id=proforma.pk,
            changes={"orderId": order.pk, "orderNumber": order.order_number},
        )
        return Response({"orderId": str(order.pk), "orderNumber": order.order_number}, status=status.HTTP_201_CREATED)
