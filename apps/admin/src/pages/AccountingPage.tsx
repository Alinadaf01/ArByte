import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bar } from "react-chartjs-2";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select } from "@/components/ui/Field";
import {
  ReportSection,
  StatGrid,
  ReportLoading,
  ReportError,
} from "@/pages/reports/ReportSection";
import {
  addWalletTransaction,
  getMonthlyProfitReport,
  getUsdWallet,
} from "@/lib/api";
import { CHART_COLORS, baseChartOptions } from "@/lib/chartTheme";
import { formatPrice, formatJalaliDateTime } from "@/lib/formatters";
import { useToast } from "@/lib/ToastContext";
import type { WalletTransactionType } from "@/types/accounting";

function MonthlyProfitSection() {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["accounting-monthly-report"],
    queryFn: getMonthlyProfitReport,
  });

  const totalRevenue =
    data?.months.reduce((sum, m) => sum + m.revenueToman, 0) ?? 0;
  const totalProfit =
    data?.months.reduce((sum, m) => sum + m.profitToman, 0) ?? 0;
  const avgMargin =
    data && data.months.length > 0
      ? data.months.reduce((sum, m) => sum + m.marginPercent, 0) /
        data.months.length
      : 0;

  return (
    <ReportSection
      title="سود ماهانه"
      description="سینک با سفارش‌های پرداخت‌شده و بهای تمام‌شده‌ی ثبت‌شده‌ی هر قلم."
    >
      {isPending ? (
        <ReportLoading />
      ) : isError ? (
        <ReportError onRetry={() => refetch()} />
      ) : data!.months.length === 0 ? (
        <p className="m-0 text-sm text-slate-500">
          هنوز برای هیچ قلمی بهای تمام‌شده ثبت نشده — از صفحه‌ی هر سفارش، بخش
          «بهای تمام‌شده» را پر کنید تا این گزارش ساخته شود.
        </p>
      ) : (
        <>
          <StatGrid
            stats={[
              { label: "جمع درآمد", value: formatPrice(totalRevenue) },
              {
                label: "جمع سود",
                value: formatPrice(totalProfit),
                tone: totalProfit >= 0 ? "success" : "danger",
              },
              { label: "میانگین حاشیه سود", value: `${avgMargin.toFixed(1)}٪` },
            ]}
          />
          <div className="h-64">
            <Bar
              data={{
                labels: [...data!.months].reverse().map((m) => m.monthLabel),
                datasets: [
                  {
                    label: "سود (تومان)",
                    data: [...data!.months].reverse().map((m) => m.profitToman),
                    backgroundColor: CHART_COLORS.brandFill,
                    borderColor: CHART_COLORS.brand,
                    borderWidth: 1.5,
                    borderRadius: 6,
                  },
                ],
              }}
              options={{
                ...baseChartOptions,
                plugins: {
                  ...baseChartOptions.plugins,
                  legend: { display: false },
                },
                scales: {
                  x: {
                    grid: { display: false },
                    ticks: { color: CHART_COLORS.text },
                  },
                  y: {
                    grid: { color: CHART_COLORS.grid },
                    ticks: { color: CHART_COLORS.text },
                  },
                },
              }}
            />
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[40rem] text-start text-sm">
              <thead>
                <tr className="border-b border-white/[0.06] text-[11px] text-slate-500">
                  <th className="px-3 py-2 font-medium">ماه</th>
                  <th className="px-3 py-2 font-medium">تعداد سفارش</th>
                  <th className="px-3 py-2 font-medium">درآمد</th>
                  <th className="px-3 py-2 font-medium">بهای تمام‌شده</th>
                  <th className="px-3 py-2 font-medium">سود</th>
                  <th className="px-3 py-2 font-medium">حاشیه سود</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.04]">
                {data!.months.map((m) => (
                  <tr key={`${m.year}-${m.month}`}>
                    <td className="px-3 py-2 font-semibold text-white">
                      {m.monthLabel}
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      {m.orderCount.toLocaleString("fa-IR")}
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      {formatPrice(m.revenueToman)}
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      {formatPrice(m.costToman)}
                    </td>
                    <td
                      className={`px-3 py-2 font-bold ${m.profitToman >= 0 ? "text-success" : "text-danger"}`}
                    >
                      {formatPrice(m.profitToman)}
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      {m.marginPercent}٪
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportSection>
  );
}

const WALLET_TYPE_LABELS: Record<WalletTransactionType, string> = {
  BUY: "خرید دلار",
  SPEND: "مصرف دلار",
  ADJUST: "اصلاح دستی",
};

function UsdWalletSection() {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [action, setAction] = useState<"buy" | "spend" | "adjust">("buy");
  const [amountUsd, setAmountUsd] = useState("");
  const [amountToman, setAmountToman] = useState("");
  const [note, setNote] = useState("");

  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["usd-wallet"],
    queryFn: getUsdWallet,
  });

  const mutation = useMutation({
    mutationFn: () =>
      addWalletTransaction({
        action,
        amountUsd: action !== "adjust" ? amountUsd : undefined,
        deltaUsd: action === "adjust" ? amountUsd : undefined,
        amountToman: action === "buy" ? Number(amountToman) : undefined,
        note: note || undefined,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["usd-wallet"] });
      toast.showSuccess("تراکنش کیف دلاری ثبت شد.");
      setAmountUsd("");
      setAmountToman("");
      setNote("");
    },
    onError: (error: unknown) =>
      toast.showError(
        error instanceof Error ? error.message : "ثبت تراکنش ناموفق بود.",
      ),
  });

  const canSubmit =
    amountUsd.trim() !== "" &&
    Number(amountUsd) !== 0 &&
    (action !== "buy" || Number(amountToman) > 0) &&
    (action !== "adjust" || note.trim() !== "");

  return (
    <ReportSection
      title="کیف دلاری"
      description="موجودی دلاری باقی‌مانده از خریدهای گرد (مثلاً فروش ۳۷۰ دلاری، خرید ۴۰۰ دلاری — ۳۰ دلار مازاد اینجا می‌ماند، نه گم می‌شود)."
    >
      {isPending ? (
        <ReportLoading />
      ) : isError ? (
        <ReportError onRetry={() => refetch()} />
      ) : (
        <>
          <StatGrid
            stats={[
              {
                label: "موجودی فعلی",
                value: `$${Number(data!.balanceUsd).toLocaleString("en-US")}`,
                tone: Number(data!.balanceUsd) >= 0 ? "success" : "danger",
              },
            ]}
          />
          <div className="grid grid-cols-1 gap-3 rounded-xl border border-white/[0.06] bg-ink-800/40 p-4 sm:grid-cols-4">
            <Field label="نوع تراکنش">
              <Select
                value={action}
                onChange={(e) => setAction(e.target.value as typeof action)}
              >
                <option value="buy">خرید دلار</option>
                <option value="spend">مصرف دلار</option>
                <option value="adjust">اصلاح دستی (+/-)</option>
              </Select>
            </Field>
            <Field label={action === "adjust" ? "مقدار (+/-)" : "مبلغ (دلار)"}>
              <Input
                type="number"
                step="0.01"
                dir="ltr"
                value={amountUsd}
                onChange={(e) => setAmountUsd(e.target.value)}
              />
            </Field>
            {action === "buy" && (
              <Field label="تومان پرداخت‌شده">
                <Input
                  type="number"
                  dir="ltr"
                  value={amountToman}
                  onChange={(e) => setAmountToman(e.target.value)}
                />
              </Field>
            )}
            <Field
              label="یادداشت"
              hint={action === "adjust" ? "الزامی" : "اختیاری"}
            >
              <Input value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
            <div className="flex items-end sm:col-span-4">
              <Button
                size="sm"
                disabled={!canSubmit || mutation.isPending}
                onClick={() => mutation.mutate()}
              >
                {mutation.isPending ? "در حال ثبت…" : "ثبت تراکنش"}
              </Button>
            </div>
          </div>
          {data!.transactions.length > 0 && (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data!.transactions.slice(0, 15).map((tx) => (
                <li
                  key={tx.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.06] bg-ink-800/40 px-3.5 py-3 text-sm"
                >
                  <span className="font-semibold text-white">
                    {WALLET_TYPE_LABELS[tx.type]}
                  </span>
                  <span
                    className={`font-bold ${Number(tx.deltaUsd) >= 0 ? "text-success" : "text-danger"}`}
                    dir="ltr"
                  >
                    {Number(tx.deltaUsd) >= 0 ? "+" : ""}
                    {tx.deltaUsd}$
                  </span>
                  {tx.amountToman != null && (
                    <span className="text-slate-400">
                      {formatPrice(tx.amountToman)}
                    </span>
                  )}
                  <span className="text-[11px] text-slate-500">
                    {formatJalaliDateTime(tx.createdAt)}
                  </span>
                  {tx.note && (
                    <span className="w-full text-xs text-slate-500">
                      {tx.note}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </ReportSection>
  );
}

export default function AccountingPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="حسابداری"
        description="سود واقعی هر سفارش و روند ماهانه — سینک با مدیریت فروش و سفارش‌ها."
      />
      <MonthlyProfitSection />
      <UsdWalletSection />
    </div>
  );
}
