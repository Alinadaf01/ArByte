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
    bucket_display = serializers.CharField(source="get_bucket_display", read_only=True)

    class Meta:
        model = UsdWalletTransaction
        fields = ["id", "type", "type_display", "bucket", "bucket_display", "delta_usd", "amount_toman", "note", "created_at"]

    def get_id(self, obj: UsdWalletTransaction) -> str:
        return str(obj.pk)


class AdminUsdWalletView(ListAPIView):
    """درخواست مدیر (اصلاح حسابداری) — سه کیف پول جدا (اصل سرمایه/سود
    دلاری/خرد دلاری) به‌جای یک کیف پول کلی؛ موجودی هر سه + جمع کل در پاسخ
    همین لیست برمی‌گردد."""

    permission_classes = [require_section("orders", action="edit")]
    serializer_class = AdminUsdWalletTransactionSerializer
    pagination_class = None
    queryset = UsdWalletTransaction.objects.all()

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        balances = accounting_services.wallet_balances_by_bucket()
        return Response(
            {
                "balancesUsd": {
                    "principal": str(balances["PRINCIPAL"]),
                    "profit": str(balances["PROFIT"]),
                    "change": str(balances["CHANGE"]),
                },
                "totalUsd": str(accounting_services.wallet_balance_usd()),
                "transactions": response.data,
            }
        )

    def post(self, request):
        data = request.data
        action = str(data.get("action", "") or "")
        note = str(data.get("note", "") or "")
        bucket = str(data.get("bucket", "") or "PRINCIPAL")
        try:
            if action == "buy":
                amount_usd = Decimal(str(data.get("amount_usd", "0")))
                amount_toman = int(data.get("amount_toman", 0))
                accounting_services.record_wallet_buy(
                    staff_user=request.user, amount_usd=amount_usd, amount_toman=amount_toman, bucket=bucket, note=note
                )
            elif action == "spend":
                amount_usd = Decimal(str(data.get("amount_usd", "0")))
                accounting_services.record_wallet_spend(staff_user=request.user, amount_usd=amount_usd, bucket=bucket, note=note)
            elif action == "adjust":
                delta_usd = Decimal(str(data.get("delta_usd", "0")))
                accounting_services.record_wallet_adjustment(
                    staff_user=request.user, delta_usd=delta_usd, bucket=bucket, note=note
                )
            else:
                return Response({"detail": "نوع تراکنش نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)
        except (InvalidOperation, TypeError, ValueError):
            return Response({"detail": "مبلغ نامعتبر است."}, status=status.HTTP_400_BAD_REQUEST)
        except AccountingError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(user=request.user, action=f"wallet_{action}", model_name="UsdWalletTransaction", object_id=0)
        return self.list(request)


class AdminMonthlyProfitReportView(APIView):
    """درخواست مدیر — گزارش ماهانه‌ی سود، سینک با سفارش‌های واقعی. دو
    بخش کاملاً جدا: سود تومانی (کالای همکار/داخلی، monthly_profit_report)
    و سود دلاری (کالای دلاری/دبی، monthly_usd_profit_report) — هیچ‌کدام
    وارد دیگری نمی‌شود، دقیقاً طبق اصلاح درخواستی مدیر."""

    permission_classes = [require_section("orders")]

    def get(self, request):
        rows = accounting_services.monthly_profit_report()
        usd_rows = accounting_services.monthly_usd_profit_report()
        balances = accounting_services.wallet_balances_by_bucket()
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
                "usdMonths": [
                    {
                        "year": row["year"],
                        "month": row["month"],
                        "monthLabel": row["month_label"],
                        "saleUsd": str(row["sale_usd"]),
                        "costUsd": str(row["cost_usd"]),
                        "profitUsd": str(row["profit_usd"]),
                        "leftoverUsd": str(row["leftover_usd"]),
                        "marginPercent": row["margin_percent"],
                        "orderCount": row["order_count"],
                    }
                    for row in usd_rows
                ],
                "walletBalanceUsd": str(accounting_services.wallet_balance_usd()),
                "walletBalancesUsd": {
                    "principal": str(balances["PRINCIPAL"]),
                    "profit": str(balances["PROFIT"]),
                    "change": str(balances["CHANGE"]),
                },
            }
        )
