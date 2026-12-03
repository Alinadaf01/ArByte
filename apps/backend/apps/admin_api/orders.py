import datetime
from decimal import Decimal, InvalidOperation

import django_filters
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.generics import ListAPIView, RetrieveAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.catalog.models import ProductVariant
from apps.orders import fulfilment, order_status, payment_state
from apps.orders import services as order_services
from apps.orders.models import Order, OrderDiscountLine, OrderItem, Payment
from apps.orders.order_status import InvalidOrderTransition, MissingSerialNumbers
from apps.orders.services import CheckoutError, InsufficientStockCheckoutError
from apps.users.models import User, phone_validator

from .activity import log_admin_action
from .permissions import require_section

# D-05 §۱/۶ — نام‌های فیلد با apps/orders/models.py بازنویسی‌شده (۹ وضعیت
# آربایت) هماهنگ شد: number->order_number، total->final_total،
# discount->discount_total، OrderStatusLog->status_history، gateway->method/
# provider/gateway، ref_id->provider_ref. tax حذف شد (نه در Prisma، پیکربندی
# نرخ مالیات هیچ‌وقت نبود).
ORDER_PREFETCH = (
    "items__units",
    "items__cost",
    "items__usd_settlement",
    "payments__receipts",
    "status_history",
    "discount_lines",
    "usd_payments",
)

# F-01 §۳ — گذارهایی که ادمین دستی از پنل می‌زند. PENDING→AWAITING_PAYMENT
# سیستمی است (چک‌اوت)؛ PAYMENT_REVIEW→AWAITING_PAYMENT فقط با رد رسید
# (payments.py) تا دلیل رد ثبت و پیامک/وضعیت پرداخت هم‌گام بماند.
_SYSTEM_ONLY_TRANSITIONS = {("PENDING", "AWAITING_PAYMENT"), ("PAYMENT_REVIEW", "AWAITING_PAYMENT")}


def admin_transitions(from_status: str) -> list[str]:
    return [
        to for to in order_status.ORDER_STATUS_TRANSITIONS.get(from_status, ())
        if (from_status, to) not in _SYSTEM_ONLY_TRANSITIONS
    ]

# سفارش‌هایی که فاکتور رسمی معنا دارد — بعد از تأیید پرداخت.
_INVOICEABLE_STATUSES = {"PAID", "PROCESSING", "READY_TO_SHIP", "SHIPPED", "DELIVERED"}


class AdminOrderUnitSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    serial_number = serializers.CharField(allow_null=True)
    keyboard_serial_number = serializers.CharField(allow_null=True)
    certificate_id = serializers.CharField()
    warranty_months_override = serializers.IntegerField(allow_null=True)
    test_period_days_override = serializers.IntegerField(allow_null=True)


class AdminOrderItemCostSerializer(serializers.Serializer):
    currency = serializers.CharField()
    cost_usd = serializers.DecimalField(max_digits=10, decimal_places=2, allow_null=True)
    shipping_cost_usd = serializers.DecimalField(max_digits=10, decimal_places=2, allow_null=True)
    fx_rate_toman = serializers.IntegerField(allow_null=True)
    cost_toman = serializers.IntegerField(allow_null=True)
    total_cost_toman = serializers.IntegerField()
    profit_toman = serializers.IntegerField()
    supplier_note = serializers.CharField()


class AdminOrderItemUsdSettlementSerializer(serializers.Serializer):
    purchase_price_usd = serializers.DecimalField(max_digits=10, decimal_places=2)
    sale_price_usd = serializers.DecimalField(max_digits=10, decimal_places=2)
    exchanger_total_usd = serializers.DecimalField(max_digits=10, decimal_places=2)
    exchanger_rate_toman = serializers.IntegerField()
    profit_usd = serializers.DecimalField(max_digits=10, decimal_places=2)
    leftover_usd = serializers.DecimalField(max_digits=10, decimal_places=2)
    note = serializers.CharField()


class AdminOrderItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    units = AdminOrderUnitSerializer(many=True, read_only=True)
    variant = serializers.IntegerField(source="variant_id", allow_null=True)
    product_name = serializers.CharField(source="product_name_snapshot")
    variant_name = serializers.CharField(source="variant_name_snapshot", allow_null=True)
    sku = serializers.CharField(source="sku_snapshot")
    price = serializers.IntegerField(source="unit_price")
    quantity = serializers.IntegerField()
    discount = serializers.IntegerField()
    subtotal = serializers.IntegerField()
    final_price = serializers.IntegerField()
    grade = serializers.CharField()
    battery_health_percent = serializers.IntegerField(allow_null=True)
    battery_cycle_count = serializers.IntegerField(allow_null=True)
    storage_health_percent = serializers.IntegerField(allow_null=True)
    cost = serializers.SerializerMethodField()
    usd_settlement = serializers.SerializerMethodField()

    def get_cost(self, obj) -> dict | None:
        cost = getattr(obj, "cost", None)
        return AdminOrderItemCostSerializer(cost).data if cost else None

    def get_usd_settlement(self, obj) -> dict | None:
        settlement = getattr(obj, "usd_settlement", None)
        return AdminOrderItemUsdSettlementSerializer(settlement).data if settlement else None


class AdminOrderReceiptSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    amount = serializers.IntegerField()
    status = serializers.CharField()
    uploaded_at = serializers.DateTimeField()
    reviewed_at = serializers.DateTimeField(allow_null=True)
    rejection_reason = serializers.CharField(allow_null=True)
    file_url = serializers.SerializerMethodField()

    def get_file_url(self, obj) -> str:
        return f"/api/admin/payments/receipts/{obj.pk}/file/"


class AdminPaymentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    receipts = AdminOrderReceiptSerializer(many=True, read_only=True)
    method = serializers.CharField()
    provider = serializers.CharField()
    gateway = serializers.CharField(allow_null=True)
    amount = serializers.IntegerField()
    status = serializers.CharField()
    provider_ref = serializers.CharField(allow_null=True)
    paid_at = serializers.DateTimeField(allow_null=True)
    failure_reason = serializers.CharField()
    bale = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()

    def get_bale(self, obj) -> dict | None:
        """AUDIT-2 §۶/§۸ — آخرین جلسه‌ی بله (بدون توکن/chat_id)."""
        if obj.method != "GATEWAY":
            return None
        session = obj.bale_sessions.order_by("-created_at").first()
        if session is None:
            return None
        return {
            "status": session.status,
            "providerPaymentChargeId": session.provider_payment_charge_id,
            "amountRial": session.amount_rial,
            "createdAt": session.created_at,
            "paidAt": session.paid_at,
            "failureReason": session.failure_reason,
        }


class AdminShipmentSerializer(serializers.Serializer):
    provider = serializers.CharField()
    cost = serializers.IntegerField()
    tracking_number = serializers.CharField(allow_null=True)
    tracking_url = serializers.CharField(allow_null=True)
    shipped_at = serializers.DateTimeField(allow_null=True)
    delivered_at = serializers.DateTimeField(allow_null=True)


class AdminOrderStatusHistorySerializer(serializers.Serializer):
    from_status = serializers.CharField(allow_null=True)
    to_status = serializers.CharField()
    note = serializers.CharField(allow_null=True)
    changed_by = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def get_changed_by(self, obj) -> str | None:
        return obj.changed_by.get_full_name() if obj.changed_by else None


class AdminOrderDiscountLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    label = serializers.CharField()
    amount = serializers.IntegerField()


class AdminUsdPaymentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    amount_usd = serializers.DecimalField(max_digits=10, decimal_places=2)
    fx_rate_toman = serializers.IntegerField()
    amount_toman = serializers.IntegerField()
    note = serializers.CharField()
    created_at = serializers.DateTimeField()


class AdminOrderSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    user = serializers.IntegerField(source="user_id")
    items = AdminOrderItemSerializer(many=True, read_only=True)
    payments = AdminPaymentSerializer(many=True, read_only=True)
    status_history = AdminOrderStatusHistorySerializer(many=True, read_only=True)
    discount_lines = AdminOrderDiscountLineSerializer(many=True, read_only=True)
    usd_payments = AdminUsdPaymentSerializer(many=True, read_only=True)
    usd_paid_total = serializers.SerializerMethodField()
    usd_outstanding = serializers.SerializerMethodField()
    usd_settled = serializers.SerializerMethodField()
    shipment = serializers.SerializerMethodField()
    user_phone = serializers.CharField(source="user.phone", default=None)
    allowed_transitions = serializers.SerializerMethodField()
    missing_serial_item_ids = serializers.SerializerMethodField()
    payment_breakdown = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id", "order_number", "user", "status", "payment_status", "payment_plan", "payment_breakdown",
            "shipping_recipient_name", "shipping_mobile", "shipping_province",
            "shipping_city", "shipping_address_line", "shipping_postal_code",
            "subtotal", "discount_total", "discount_lines", "shipping_cost", "final_total", "cancel_reason",
            "shipping_method_name", "invoice_type", "company_name", "national_id", "economic_code",
            "registration_number", "user_phone", "allowed_transitions", "missing_serial_item_ids",
            "price_usd", "usd_payments", "usd_paid_total", "usd_outstanding", "usd_settled",
            "items", "payments", "shipment", "status_history",
            "created_at", "updated_at", "paid_at", "shipped_at", "delivered_at",
        ]

    def get_id(self, obj: Order) -> str:
        return str(obj.pk)

    def get_payment_breakdown(self, obj: Order) -> dict:
        return payment_state.breakdown(obj)

    def get_allowed_transitions(self, obj: Order) -> list[str]:
        return admin_transitions(obj.status)

    def get_missing_serial_item_ids(self, obj: Order) -> list[int]:
        return order_status._missing_serial_item_ids(obj)

    def get_shipment(self, obj: Order) -> dict | None:
        shipment = getattr(obj, "shipment", None)
        return AdminShipmentSerializer(shipment).data if shipment else None

    def get_usd_paid_total(self, obj: Order) -> str | None:
        return str(obj.usd_paid_total) if obj.price_usd is not None else None

    def get_usd_outstanding(self, obj: Order) -> str | None:
        return str(obj.usd_outstanding) if obj.price_usd is not None else None

    def get_usd_settled(self, obj: Order) -> bool | None:
        return obj.usd_settled if obj.price_usd is not None else None


class AdminOrderFilter(django_filters.FilterSet):
    status = django_filters.CharFilter(field_name="status")
    user = django_filters.NumberFilter(field_name="user_id")
    dateFrom = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    dateTo = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    search = django_filters.CharFilter(method="filter_search")
    readyWithoutSerial = django_filters.BooleanFilter(method="filter_ready_without_serial")

    class Meta:
        model = Order
        fields = []

    def filter_search(self, queryset, name, value):
        """F-01 §۳ — شماره سفارش یا موبایل (گیرنده یا صاحب حساب)."""
        value = value.strip()
        if not value:
            return queryset
        return queryset.filter(
            Q(order_number__icontains=value) | Q(shipping_mobile__icontains=value) | Q(user__phone__icontains=value)
        )

    def filter_ready_without_serial(self, queryset, name, value):
        """داشبورد — «آماده‌ی ارسال بدون سریال»: در حال پردازش با دست‌کم یک واحد بی‌سریال."""
        if not value:
            return queryset
        return queryset.filter(
            Q(items__units__serial_number__isnull=True) | Q(items__units__serial_number=""), status="PROCESSING"
        ).distinct()


class AdminOrderListView(ListAPIView):
    permission_classes = [require_section("orders")]
    serializer_class = AdminOrderSerializer
    filterset_class = AdminOrderFilter
    queryset = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH)


class AdminOrderDetailView(RetrieveAPIView):
    permission_classes = [require_section("orders")]
    serializer_class = AdminOrderSerializer
    queryset = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH)


def _transition_response(order: Order, to_status: str, /, **kwargs) -> Response:
    try:
        order_status.transition_to(order, to_status, **kwargs)
    except InvalidOrderTransition as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except MissingSerialNumbers as exc:
        return Response(
            {"detail": str(exc), "orderItemIds": exc.order_item_ids},
            status=status.HTTP_400_BAD_REQUEST,
        )
    order.refresh_from_db()
    return Response(AdminOrderSerializer(order).data)


def _ship_response(order: Order, **kwargs) -> Response:
    """AUDIT §۱۲.۱۵ — Shipment + SHIPPED اتمیک (apps/orders/fulfilment.ship_order)."""
    try:
        fulfilment.ship_order(order.pk, **kwargs)
    except InvalidOrderTransition as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    order.refresh_from_db()
    return Response(AdminOrderSerializer(order).data)


class AdminOrderInvoicePdfView(APIView):
    """Same document and cache as the customer-facing invoice — see
    apps/documents/invoice.py."""

    permission_classes = [require_section("orders")]

    def get(self, request, pk):
        from apps.documents.invoice import get_invoice_pdf
        from apps.documents.responses import pdf_filename, pdf_response

        order = get_object_or_404(Order, pk=pk)
        if order.status not in _INVOICEABLE_STATUSES:
            return Response(
                {"detail": "فاکتور فقط برای سفارش‌های پرداخت‌شده در دسترس است."}, status=status.HTTP_400_BAD_REQUEST
            )
        pdf_bytes = get_invoice_pdf(order)
        return pdf_response(pdf_bytes, pdf_filename(f"invoice-{order.order_number}"))


class AdminOrderPackingSlipPdfView(APIView):
    permission_classes = [require_section("orders")]

    def get(self, request, pk):
        from apps.documents.packing_slip import render_packing_slip_pdf
        from apps.documents.responses import pdf_filename, pdf_response

        order = get_object_or_404(Order.objects.prefetch_related("items__units"), pk=pk)
        pdf_bytes = render_packing_slip_pdf(order)
        return pdf_response(pdf_bytes, pdf_filename(f"packing-slip-{order.order_number}"))


class AdminOrderWarrantyCardsPdfView(APIView):
    permission_classes = [require_section("orders")]

    def get(self, request, pk):
        from apps.documents.responses import pdf_filename, pdf_response
        from apps.documents.warranty_card import render_warranty_cards_pdf

        order = get_object_or_404(Order, pk=pk)
        pdf_bytes = render_warranty_cards_pdf(order)
        return pdf_response(pdf_bytes, pdf_filename(f"warranty-cards-{order.order_number}"))


class AdminOrderShippingLabelPdfView(APIView):
    permission_classes = [require_section("orders")]

    def get(self, request, pk):
        from apps.documents.responses import pdf_filename, pdf_response
        from apps.documents.shipping_label import render_shipping_label_pdf

        order = get_object_or_404(Order.objects.select_related("shipment"), pk=pk)
        pdf_bytes = render_shipping_label_pdf(order)
        return pdf_response(pdf_bytes, pdf_filename(f"shipping-label-{order.order_number}"))


class AdminDailyShippingListPdfView(APIView):
    permission_classes = [require_section("orders")]

    def get(self, request):
        from apps.documents.daily_shipping_list import render_daily_shipping_list_pdf
        from apps.documents.responses import pdf_filename, pdf_response

        date_param = request.query_params.get("date")
        target_date = datetime.date.fromisoformat(date_param) if date_param else timezone.localdate()

        orders = (
            Order.objects.filter(status="PROCESSING", updated_at__date=target_date)
            .prefetch_related("items")
            .order_by("order_number")
        )
        pdf_bytes = render_daily_shipping_list_pdf(orders, target_date=target_date)
        return pdf_response(pdf_bytes, pdf_filename(f"daily-shipping-list-{target_date.isoformat()}"))


class AdminOrderMarkPaidView(APIView):
    """کارت‌به‌کارت این از طریق تأیید رسید انجام می‌شود
    (AdminReceiptApproveView، apps/admin_api/payments.py)، نه این مسیر —
    این endpoint برای گذار دستی ادمین (مثلاً واریز نقدی خارج از سیستم) باقی
    مانده."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        if order.status not in ("AWAITING_PAYMENT", "PAYMENT_REVIEW"):
            return Response({"detail": "این سفارش در مرحله‌ی پرداخت نیست."}, status=status.HTTP_400_BAD_REQUEST)
        # AUDIT-2 — «پرداخت‌شده» یعنی همه‌ی سهم‌های باز تأیید دستی می‌شوند (ثبت در هر Payment)،
        # نه پرچم کلی روی سفارش؛ ترکیب پرداخت در پنل درست می‌ماند.
        open_payments = [p for p in payment_state.active_payments(order) if p.status != "CONFIRMED"]
        if not payment_state.active_payments(order):
            # سفارش بدون ردیف پرداخت (مثلاً واریز نقدی بیرون از سیستم): یک سهم دستی.
            open_payments = [
                Payment.objects.create(
                    order=order, method="MANUAL_CARD_TO_CARD", amount=order.final_total, status="UNPAID"
                )
            ]
        for payment in open_payments:
            payment_state.confirm_payment(payment, provider_ref="manual", user=request.user, note="تأیید دستی ادمین")
        log_admin_action(user=request.user, action="mark_paid", model_name="Order", object_id=order.pk)
        order.refresh_from_db()
        return Response(AdminOrderSerializer(order).data)


class AdminOrderStartProcessingView(APIView):
    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        response = _transition_response(order, "PROCESSING", user=request.user)
        if response.status_code == 200:
            log_admin_action(user=request.user, action="start_processing", model_name="Order", object_id=order.pk)
        return response


class AdminOrderReadyToShipView(APIView):
    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        response = _transition_response(order, "READY_TO_SHIP", user=request.user)
        if response.status_code == 200:
            log_admin_action(user=request.user, action="ready_to_ship", model_name="Order", object_id=order.pk)
        return response


class AdminOrderMarkShippedView(APIView):
    """Shipment باید قبل از گذار به SHIPPED با اطلاعات رهگیری ساخته/به‌روز
    شده باشد (order_status.transition_to «SHIPPED» فرض می‌کند از قبل هست)."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        tracking_number = str(request.data.get("tracking_number", "") or "").strip()
        if not tracking_number:
            return Response(
                {"detail": "کد رهگیری برای ثبت ارسال الزامی است."}, status=status.HTTP_400_BAD_REQUEST
            )
        response = _ship_response(
            order,
            provider=str(request.data.get("provider", "") or ""),
            tracking_number=tracking_number,
            tracking_url=request.data.get("tracking_url") or None,
            user=request.user,
        )
        if response.status_code == 200:
            log_admin_action(user=request.user, action="mark_shipped", model_name="Order", object_id=order.pk)
        return response


class AdminOrderMarkDeliveredView(APIView):
    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        response = _transition_response(order, "DELIVERED", user=request.user)
        if response.status_code == 200:
            log_admin_action(user=request.user, action="mark_delivered", model_name="Order", object_id=order.pk)
        return response


class AdminOrderCancelView(APIView):
    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        reason = request.data.get("reason", "")
        response = _transition_response(order, "CANCELLED", note=reason, user=request.user)
        if response.status_code == 200:
            log_admin_action(user=request.user, action="cancel", model_name="Order", object_id=order.pk)
        return response


class AdminOrderTransitionView(APIView):
    """F-01 §۳ — یک مسیر برای همه‌ی گذارهای دستی پنل: `{to, note}`؛ برای
    SHIPPED `provider` و `trackingNumber` هم لازم است. فقط گذارهای
    `admin_transitions()` مجازند (همان فهرستی که پنل دکمه‌اش را نشان می‌دهد)."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        to_status = str(request.data.get("to", ""))
        note = str(request.data.get("note", "") or "").strip()
        if to_status not in admin_transitions(order.status):
            return Response({"detail": f"گذار {order.status} → {to_status} از پنل مجاز نیست."}, status=status.HTTP_400_BAD_REQUEST)
        if to_status == "SHIPPED":
            tracking_number = str(request.data.get("tracking_number", "") or "").strip()
            provider = str(request.data.get("provider", "") or "").strip()
            if not tracking_number or not provider:
                return Response({"detail": "شرکت ارسال و کد رهگیری برای ثبت ارسال الزامی است."}, status=status.HTTP_400_BAD_REQUEST)
            response = _ship_response(
                order, provider=provider, tracking_number=tracking_number, tracking_url=None,
                user=request.user, note=note,
            )
        else:
            response = _transition_response(order, to_status, user=request.user, note=note)
        if response.status_code == 200:
            if to_status == "PAID":
                order_status.sync_payment_status(order, "CONFIRMED")
            log_admin_action(user=request.user, action=f"transition:{to_status}", model_name="Order", object_id=order.pk)
        return response


class AdminOrderSerialsView(APIView):
    """F-01 §۳ — ورود سریال هر واحد: `{units: [{id, serialNumber,
    warrantyMonths, testPeriodDays}]}`. دو فیلد آخر اختیاری‌اند (override
    اختصاصی همین واحد روی کارت گارانتی — خالی یعنی پیش‌فرض محصول/سایت). فقط
    تا قبل از READY_TO_SHIP (بعد از آن کارت گارانتی/بسته‌بندی چاپ شده‌اند)."""

    permission_classes = [require_section("orders", action="edit")]
    _EDITABLE_STATUSES = {"PAID", "PROCESSING"}

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        try:
            fulfilment.set_serials(
                order.pk, request.data.get("units") or [], editable_statuses=self._EDITABLE_STATUSES
            )
        except fulfilment.FulfilmentError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_admin_action(user=request.user, action="set_serials", model_name="Order", object_id=order.pk)
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data)


class AdminOrderVariantSearchSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    product_name = serializers.CharField(source="product.name")
    available = serializers.SerializerMethodField()

    class Meta:
        model = ProductVariant
        fields = ["id", "sku", "name", "product_name", "final_price", "available"]

    def get_id(self, obj) -> str:
        return str(obj.pk)

    def get_available(self, obj) -> int:
        from apps.public_api.cart_service import available_quantity_for

        return available_quantity_for(obj)


class AdminOrderVariantSearchView(ListAPIView):
    """جست‌وجوی واریانت برای فرم «سفارش دستی» — زیر دسترسی orders (نه
    pricing) تا کارمند فقط-سفارش هم بتواند محصول انتخاب کند."""

    permission_classes = [require_section("orders")]
    serializer_class = AdminOrderVariantSearchSerializer
    pagination_class = None

    def get_queryset(self):
        term = str(self.request.query_params.get("search", "")).strip()
        qs = ProductVariant.objects.select_related("product", "inventory").filter(
            deleted_at__isnull=True, product__deleted_at__isnull=True
        )
        if term:
            qs = qs.filter(Q(sku__icontains=term) | Q(product__name__icontains=term) | Q(name__icontains=term))
        return qs.order_by("product__name", "sku")[:20]


class AdminOrderUpdateAddressView(APIView):
    """درخواست مدیر — سفارش پرداخت‌شده‌ای که آدرسش اشتباه ثبت شده باید قابل
    اصلاح باشد؛ فاکتور (مشتری هم) خودش با تغییر Order.updated_at دوباره از
    DB تازه رندر می‌شود، apps.documents.invoice.get_invoice_pdf."""

    permission_classes = [require_section("orders", action="edit")]

    def patch(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        data = request.data
        mobile = str(data.get("mobile", "") or "").strip()
        try:
            phone_validator(mobile)
        except Exception:
            return Response({"detail": "شماره موبایل نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        before = {
            "shippingRecipientName": order.shipping_recipient_name,
            "shippingMobile": order.shipping_mobile,
            "shippingProvince": order.shipping_province,
            "shippingCity": order.shipping_city,
            "shippingAddressLine": order.shipping_address_line,
            "shippingPostalCode": order.shipping_postal_code,
        }
        try:
            order_services.admin_update_shipping_address(
                order=order,
                recipient_name=str(data.get("recipient_name", "") or "").strip(),
                mobile=mobile,
                province=str(data.get("shipping_province", "") or "").strip(),
                city=str(data.get("shipping_city", "") or "").strip(),
                address_line=str(data.get("shipping_address_line", "") or "").strip(),
                postal_code=data.get("shipping_postal_code") or None,
            )
        except CheckoutError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            user=request.user,
            action="update_shipping_address",
            model_name="Order",
            object_id=order.pk,
            changes={
                "before": before,
                "after": {
                    "shippingRecipientName": order.shipping_recipient_name,
                    "shippingMobile": order.shipping_mobile,
                    "shippingProvince": order.shipping_province,
                    "shippingCity": order.shipping_city,
                    "shippingAddressLine": order.shipping_address_line,
                    "shippingPostalCode": order.shipping_postal_code,
                },
            },
        )
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data)


class AdminOrderReplaceItemView(APIView):
    """درخواست مدیر — محصولی که مشتری خریده باید با محصول دیگری جایگزین شود
    (فاکتور هم باید درست شود). فقط تا قبل از SHIPPED (ر.ک.
    order_services.admin_replace_order_item) — بعد از آن موجودی واقعاً کسر
    شده و این دیگر «اصلاح قبل از ارسال» نیست."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk, item_id):
        order = get_object_or_404(Order, pk=pk)
        item = get_object_or_404(OrderItem, pk=item_id, order=order)
        data = request.data
        try:
            new_variant_id = int(data["variant_id"])
        except (KeyError, TypeError, ValueError):
            return Response({"detail": "محصول جدید نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            quantity = int(data.get("quantity", item.quantity))
        except (TypeError, ValueError):
            return Response({"detail": "تعداد نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)
        unit_price = data.get("unit_price")
        try:
            unit_price = int(unit_price) if unit_price not in (None, "") else None
        except (TypeError, ValueError):
            return Response({"detail": "قیمت واحد نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        before = {
            "variantId": item.variant_id,
            "productName": item.product_name_snapshot,
            "sku": item.sku_snapshot,
            "unitPrice": item.unit_price,
            "quantity": item.quantity,
        }
        try:
            order_services.admin_replace_order_item(
                staff_user=request.user,
                order=order,
                item=item,
                new_variant_id=new_variant_id,
                quantity=quantity,
                unit_price=unit_price,
                grade=str(data.get("grade") or "").strip(),
                battery_health_percent=(
                    int(data["battery_health_percent"])
                    if data.get("battery_health_percent") not in (None, "")
                    else None
                ),
                battery_cycle_count=(
                    int(data["battery_cycle_count"]) if data.get("battery_cycle_count") not in (None, "") else None
                ),
                storage_health_percent=(
                    int(data["storage_health_percent"])
                    if data.get("storage_health_percent") not in (None, "")
                    else None
                ),
            )
        except InsufficientStockCheckoutError as exc:
            return Response(
                {"detail": "موجودی محصول جدید کافی نیست.", "shortages": exc.shortages},
                status=status.HTTP_409_CONFLICT,
            )
        except CheckoutError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        item.refresh_from_db()
        log_admin_action(
            user=request.user,
            action="replace_order_item",
            model_name="OrderItem",
            object_id=item.pk,
            changes={
                "before": before,
                "after": {
                    "variantId": item.variant_id,
                    "productName": item.product_name_snapshot,
                    "sku": item.sku_snapshot,
                    "unitPrice": item.unit_price,
                    "quantity": item.quantity,
                },
            },
        )
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data)


class AdminOrderItemCostView(APIView):
    """درخواست مدیر — بهای تمام‌شده‌ی این قلم (دلاری از دبی یا تومانی از
    همکار داخلی) برای محاسبه‌ی دقیق سود؛ مستقیم روی صفحه‌ی سفارش، سینک با
    مدیریت فروش (apps.accounting.services.monthly_profit_report)."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk, item_id):
        from decimal import Decimal, InvalidOperation

        from apps.accounting import services as accounting_services
        from apps.accounting.services import AccountingError

        order = get_object_or_404(Order, pk=pk)
        item = get_object_or_404(OrderItem, pk=item_id, order=order)
        data = request.data
        currency = str(data.get("currency", "") or "").upper()

        def _decimal(key):
            value = data.get(key)
            if value in (None, ""):
                return None
            try:
                return Decimal(str(value))
            except InvalidOperation:
                raise AccountingError(f"{key} نامعتبر است.") from None

        def _int(key):
            value = data.get(key)
            if value in (None, ""):
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                raise AccountingError(f"{key} نامعتبر است.") from None

        try:
            accounting_services.set_order_item_cost(
                staff_user=request.user,
                order_item=item,
                currency=currency,
                cost_usd=_decimal("cost_usd"),
                shipping_cost_usd=_decimal("shipping_cost_usd"),
                fx_rate_toman=_int("fx_rate_toman"),
                cost_toman=_int("cost_toman"),
                supplier_note=str(data.get("supplier_note", "") or ""),
            )
        except AccountingError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(user=request.user, action="set_order_item_cost", model_name="OrderItem", object_id=item.pk)
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data)


class AdminOrderItemUsdSettlementView(APIView):
    """درخواست مدیر (اصلاح حسابداری) — تسویه‌ی دلاری این قلم (کالای دلاری
    دبی): جایگزین AdminOrderItemCostView برای این دسته کالا، چون سود آن‌ها
    هرگز نباید تومانی گزارش شود (apps.accounting.services.settle_usd_item)."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk, item_id):
        from decimal import Decimal, InvalidOperation

        from apps.accounting import services as accounting_services
        from apps.accounting.services import AccountingError

        order = get_object_or_404(Order, pk=pk)
        item = get_object_or_404(OrderItem, pk=item_id, order=order)
        data = request.data

        def _decimal(key):
            value = data.get(key)
            try:
                return Decimal(str(value))
            except (InvalidOperation, TypeError):
                raise AccountingError(f"{key} نامعتبر است.") from None

        try:
            accounting_services.settle_usd_item(
                staff_user=request.user,
                order_item=item,
                purchase_price_usd=_decimal("purchase_price_usd"),
                sale_price_usd=_decimal("sale_price_usd"),
                exchanger_total_usd=_decimal("exchanger_total_usd"),
                exchanger_rate_toman=int(data.get("exchanger_rate_toman", 0) or 0),
                note=str(data.get("note", "") or ""),
            )
        except AccountingError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)
        except (TypeError, ValueError):
            return Response({"detail": "مقدار نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(user=request.user, action="settle_usd_item", model_name="OrderItem", object_id=item.pk)
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data)


class AdminOrderDiscountLineCreateView(APIView):
    """درخواست مدیر — تخفیف روی سفارشی که قبلاً ثبت شده (مثلاً هم‌زمان با
    جایگزینی قلم) بدون نیاز به لغو و ثبت دستی از نو."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        data = request.data
        label = str(data.get("label", "") or "").strip()
        try:
            amount = int(data.get("amount") or 0)
        except (TypeError, ValueError):
            return Response({"detail": "مبلغ تخفیف نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            order_services.admin_add_order_discount_line(order=order, label=label, amount=amount)
        except CheckoutError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            user=request.user, action="add_discount_line", model_name="Order", object_id=order.pk,
            changes={"label": label, "amount": amount},
        )
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data, status=status.HTTP_201_CREATED)


class AdminOrderDiscountLineDeleteView(APIView):
    permission_classes = [require_section("orders", action="edit")]

    def delete(self, request, pk, line_id):
        order = get_object_or_404(Order, pk=pk)
        discount_line = get_object_or_404(OrderDiscountLine, pk=line_id, order=order)
        label, amount = discount_line.label, discount_line.amount

        try:
            order_services.admin_remove_order_discount_line(order=order, discount_line=discount_line)
        except CheckoutError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            user=request.user, action="remove_discount_line", model_name="Order", object_id=order.pk,
            changes={"label": label, "amount": amount},
        )
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data)


class AdminUsdPresaleOrderCreateView(APIView):
    """درخواست مدیر — پیش‌فروش دلاری (مثلاً لپ‌تاپ آکبند که قیمتش با مشتری
    دلاری بسته شده، هنوز از دبی نرسیده). مشتری با موبایل پیدا/ساخته می‌شود،
    عیناً سفارش دستی معمولی."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request):
        data = request.data
        mobile = str(data.get("mobile", "") or "").strip()
        try:
            phone_validator(mobile)
        except Exception:
            return Response({"detail": "شماره موبایل نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        recipient_name = str(data.get("recipient_name", "") or "").strip()
        province = str(data.get("shipping_province", "") or "").strip()
        city = str(data.get("shipping_city", "") or "").strip()
        address_line = str(data.get("shipping_address_line", "") or "").strip()
        if not recipient_name or not province or not city or not address_line:
            return Response({"detail": "گیرنده، استان، شهر و نشانی الزامی‌اند."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            variant_id = int(data["variant_id"])
            price_usd = Decimal(str(data["price_usd"]))
            initial_payment_usd = Decimal(str(data["initial_payment_usd"]))
            initial_fx_rate_toman = int(data["initial_fx_rate_toman"])
        except (KeyError, TypeError, ValueError, InvalidOperation):
            return Response({"detail": "محصول، قیمت دلاری و پرداخت اولیه نامعتبرند."}, status=status.HTTP_400_BAD_REQUEST)

        customer_user, _ = User.objects.get_or_create(
            phone=mobile, defaults={"is_verified": True, "first_name": recipient_name}
        )

        try:
            order = order_services.admin_create_usd_presale_order(
                staff_user=request.user,
                customer_user=customer_user,
                recipient_name=recipient_name,
                recipient_phone=mobile,
                province=province,
                city=city,
                address_line=address_line,
                postal_code=data.get("shipping_postal_code") or None,
                variant_id=variant_id,
                price_usd=price_usd,
                initial_payment_usd=initial_payment_usd,
                initial_fx_rate_toman=initial_fx_rate_toman,
            )
        except CheckoutError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(user=request.user, action="create_usd_presale_order", model_name="Order", object_id=order.pk)
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data, status=status.HTTP_201_CREATED)


class AdminOrderUsdPaymentCreateView(APIView):
    """درخواست مدیر — قسط دلاری بعدی (مثلاً وقتی لپ‌تاپ رسید و نصفه‌ی دوم
    با نرخ همان روز تسویه می‌شود)."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        data = request.data
        try:
            amount_usd = Decimal(str(data["amount_usd"]))
            fx_rate_toman = int(data["fx_rate_toman"])
        except (KeyError, TypeError, ValueError, InvalidOperation):
            return Response({"detail": "مبلغ و نرخ نامعتبرند."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            order_services.admin_add_usd_payment(
                order=order, staff_user=request.user, amount_usd=amount_usd, fx_rate_toman=fx_rate_toman,
                note=str(data.get("note", "") or ""),
            )
        except CheckoutError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            user=request.user, action="add_usd_payment", model_name="Order", object_id=order.pk,
            changes={"amountUsd": str(amount_usd), "fxRateToman": fx_rate_toman},
        )
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data)


class AdminManualOrderCreateView(APIView):
    """سفارشی که در واتس‌اپ/تلفن با مشتری نهایی شده، مستقیم از پنل ثبت
    می‌شود — بدون این‌که مشتری خودش چک‌اوت کند (که در نشست جعل‌هویت هم
    عمداً مسدود است، §۶ الحاقیه). مشتری با موبایل پیدا یا ساخته می‌شود
    (`is_verified=True` چون کارمند احراز هویتش کرده، دقیقاً طبق
    apps/users/models.py's User docstring)."""

    permission_classes = [require_section("orders", action="edit")]

    def post(self, request):
        data = request.data
        mobile = str(data.get("mobile", "") or "").strip()
        try:
            phone_validator(mobile)
        except Exception:
            return Response({"detail": "شماره موبایل نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        recipient_name = str(data.get("recipient_name", "") or "").strip()
        province = str(data.get("shipping_province", "") or "").strip()
        city = str(data.get("shipping_city", "") or "").strip()
        address_line = str(data.get("shipping_address_line", "") or "").strip()
        if not recipient_name or not province or not city or not address_line:
            return Response({"detail": "گیرنده، استان، شهر و نشانی الزامی‌اند."}, status=status.HTTP_400_BAD_REQUEST)

        raw_items = data.get("items") or []
        if not isinstance(raw_items, list) or not raw_items:
            return Response({"detail": "حداقل یک قلم برای سفارش لازم است."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            items = [
                {
                    "variant_id": int(row["variant_id"]),
                    "quantity": int(row["quantity"]),
                    # درخواست مدیر — قیمت دستی برای همین واحدِ فیزیکی (ر.ک.
                    # admin_create_order) + مشخصات وضعیت برای نمایش روی فاکتور.
                    "unit_price": int(row["unit_price"]) if row.get("unit_price") not in (None, "") else None,
                    "grade": row.get("grade"),
                    "battery_health_percent": (
                        int(row["battery_health_percent"])
                        if row.get("battery_health_percent") not in (None, "")
                        else None
                    ),
                    "battery_cycle_count": (
                        int(row["battery_cycle_count"]) if row.get("battery_cycle_count") not in (None, "") else None
                    ),
                    "storage_health_percent": (
                        int(row["storage_health_percent"])
                        if row.get("storage_health_percent") not in (None, "")
                        else None
                    ),
                }
                for row in raw_items
            ]
        except (KeyError, TypeError, ValueError):
            return Response({"detail": "قلم سفارش نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)

        payment_plan = str(data.get("payment_plan", "") or "BANK_TRANSFER")
        mark_paid = bool(data.get("mark_paid", False))
        raw_discount_lines = data.get("discount_lines") or []
        if not isinstance(raw_discount_lines, list):
            return Response({"detail": "فهرست تخفیف‌ها نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)
        discount_lines = [{"label": row.get("label"), "amount": row.get("amount")} for row in raw_discount_lines]

        customer_user, _ = User.objects.get_or_create(
            phone=mobile, defaults={"is_verified": True, "first_name": recipient_name}
        )

        try:
            order = order_services.admin_create_order(
                staff_user=request.user,
                customer_user=customer_user,
                recipient_name=recipient_name,
                recipient_phone=mobile,
                province=province,
                city=city,
                address_line=address_line,
                postal_code=data.get("shipping_postal_code") or None,
                items=items,
                payment_plan=payment_plan,
                mark_paid=mark_paid,
                discount_lines=discount_lines,
            )
        except InsufficientStockCheckoutError as exc:
            return Response(
                {
                    "detail": "موجودی برخی اقلام کافی نیست.",
                    "shortages": exc.shortages,
                },
                status=status.HTTP_409_CONFLICT,
            )
        except CheckoutError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)
        except payment_state.PaymentPlanError as exc:
            return Response({"detail": exc.message}, status=exc.status)

        log_admin_action(user=request.user, action="create_manual_order", model_name="Order", object_id=order.pk)
        order = Order.objects.select_related("user", "shipment").prefetch_related(*ORDER_PREFETCH).get(pk=order.pk)
        return Response(AdminOrderSerializer(order).data, status=status.HTTP_201_CREATED)
