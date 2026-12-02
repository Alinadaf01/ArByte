from decimal import Decimal, InvalidOperation

from rest_framework import serializers, status
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting import services as accounting_services
from apps.accounting.models import UsdWalletTransaction
from apps.accounting.services import AccountingError

from .activity import log_admin_action
from .permissions import require_section


class AdminUsdWalletTransactionSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    type_display = serializers.CharField(source="get_type_display", read_only=True)

    class Meta:
        model = UsdWalletTransaction
        fields = ["id", "type", "type_display", "delta_usd", "amount_toman", "note", "created_at"]

    def get_id(self, obj: UsdWalletTransaction) -> str:
        return str(obj.pk)


class AdminUsdWalletView(ListAPIView):
    """درخواست مدیر — کیف دلاری: جلوی گم‌شدن مانده‌ی دلاری (مثلاً ۳۰ دلار
    باقی‌مانده وقتی ۴۰۰ دلار خریده‌اید ولی ۳۷۰ دلار مصرف شده) را می‌گیرد؛
    موجودی فعلی همیشه در پاسخ همین لیست هم برمی‌گردد."""

    permission_classes = [require_section("orders", action="edit")]
    serializer_class = AdminUsdWalletTransactionSerializer
    pagination_class = None
    queryset = UsdWalletTransaction.objects.all()

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({"balanceUsd": str(accounting_services.wallet_balance_usd()), "transactions": response.data})

    def post(self, request):
        data = request.data
        action = str(data.get("action", "") or "")
        note = str(data.get("note", "") or "")
        try:
            if action == "buy":
                amount_usd = Decimal(str(data.get("amount_usd", "0")))
                amount_toman = int(data.get("amount_toman", 0))
                accounting_services.record_wallet_buy(
                    staff_user=request.user, amount_usd=amount_usd, amount_toman=amount_toman, note=note
                )
            elif action == "spend":
                amount_usd = Decimal(str(data.get("amount_usd", "0")))
                accounting_services.record_wallet_spend(staff_user=request.user, amount_usd=amount_usd, note=note)
            elif action == "adjust":
                delta_usd = Decimal(str(data.get("delta_usd", "0")))
                accounting_services.record_wallet_adjustment(staff_user=request.user, delta_usd=delta_usd, note=note)
            else:
                return Response({"detail": "نوع تراکنش نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)
        except (InvalidOperation, TypeError, ValueError):
            return Response({"detail": "مبلغ نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)
        except AccountingError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(user=request.user, action=f"wallet_{action}", model_name="UsdWalletTransaction", object_id=0)
        return self.list(request)


class AdminMonthlyProfitReportView(APIView):
    """درخواست مدیر — گزارش ماهانه‌ی سود، سینک با سفارش‌های واقعی
    (apps.accounting.services.monthly_profit_report)."""

    permission_classes = [require_section("orders")]

    def get(self, request):
        rows = accounting_services.monthly_profit_report()
        return Response(
            {
                "months": [
                    {
                        "year": row["year"],
                        "month": row["month"],
                        "monthLabel": row["month_label"],
                        "revenueToman": row["revenue_toman"],
                        "costToman": row["cost_toman"],
                        "profitToman": row["profit_toman"],
                        "marginPercent": row["margin_percent"],
                        "orderCount": row["order_count"],
                    }
                    for row in rows
                ],
                "walletBalanceUsd": str(accounting_services.wallet_balance_usd()),
            }
        )
