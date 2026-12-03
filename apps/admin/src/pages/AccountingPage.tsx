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
import type { WalletBucket, WalletTransactionType } from "@/types/accounting";

function formatUsd(value: string | number): string {
  const n = Number(value);
  return `${n >= 0 ? "" : "-"}$${Math.abs(n).toLocaleString("en-US")}`;
}

/** درخواست مدیر (اصلاح حسابداری) — سود تومانی فقط برای کالای همکار/داخلی؛
 * کالای دلاری (دبی) اصلاً اینجا ظاهر نمی‌شود، چون cost آن خالی می‌ماند. */
function MonthlyTomanProfitSection() {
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
      title="سود تومانی ماهانه (کالای همکار داخلی)"
      description="فقط کالاهایی که خرید و فروششان تومانی است — سود دلاری کالای دبی اینجا وارد نمی‌شود، در بخش جدا پایین‌تر است."
    >
      {isPending ? (
        <ReportLoading />
      ) : isError ? (
        <ReportError onRetry={() => refetch()} />
      ) : data!.months.length === 0 ? (
        <p className="m-0 text-sm text-slate-500">
          هنوز برای هیچ قلم تومانی بهای تمام‌شده ثبت نشده — از صفحه‌ی هر سفارش،
          بخش «بهای تمام‌شده» را پر کنید تا این گزارش ساخته شود.
        </p>
      ) : (
        <>
          <StatGrid
            stats={[
              { label: "جمع درآمد", value: formatPrice(totalRevenue) },
              {
                label: "جمع سود تومانی",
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

/** درخواست مدیر (اصلاح حسابداری) — سود دلاری، کاملاً جدا از سود تومانی
 * بالا؛ به دلار نمایش داده می‌شود، بدون تبدیل به تومان، تا نرخ لحظه‌ی
 * گزارش با نرخ لحظه‌ی فروش قاطی نشود. */
function MonthlyUsdProfitSection() {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["accounting-monthly-report"],
    queryFn: getMonthlyProfitReport,
  });

  const months = data?.usdMonths ?? [];
  const totalSale = months.reduce((sum, m) => sum + Number(m.saleUsd), 0);
  const totalProfit = months.reduce((sum, m) => sum + Number(m.profitUsd), 0);
  const totalLeftover = months.reduce(
    (sum, m) => sum + Number(m.leftoverUsd),
    0,
  );

  return (
    <ReportSection
      title="سود دلاری ماهانه (کالای دبی)"
      description="کالاهایی که با «تسویه‌ی دلاری» ثبت شده‌اند — سود همیشه به دلار، هرگز وارد سود تومانی بالا نمی‌شود."
    >
      {isPending ? (
        <ReportLoading />
      ) : isError ? (
        <ReportError onRetry={() => refetch()} />
      ) : months.length === 0 ? (
        <p className="m-0 text-sm text-slate-500">
          هنوز برای هیچ کالای دلاری «تسویه‌ی دلاری» ثبت نشده — از صفحه‌ی هر
          سفارش، بخش «بهای تمام‌شده» را روی حالت «دلاری (دبی)» بزنید.
        </p>
      ) : (
        <>
          <StatGrid
            stats={[
              { label: "جمع فروش دلاری", value: formatUsd(totalSale) },
              {
                label: "جمع سود دلاری",
                value: formatUsd(totalProfit),
                tone: totalProfit >= 0 ? "success" : "danger",
              },
              { label: "جمع باقیمانده‌ی خرد", value: formatUsd(totalLeftover) },
            ]}
          />
          <div className="h-64">
            <Bar
              data={{
                labels: [...months].reverse().map((m) => m.monthLabel),
                datasets: [
                  {
                    label: "سود دلاری ($)",
                    data: [...months].reverse().map((m) => Number(m.profitUsd)),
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
                  <th className="px-3 py-2 font-medium">فروش</th>
                  <th className="px-3 py-2 font-medium">خرید</th>
                  <th className="px-3 py-2 font-medium">سود دلاری</th>
                  <th className="px-3 py-2 font-medium">باقیمانده‌ی خرد</th>
                  <th className="px-3 py-2 font-medium">حاشیه سود</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.04]">
                {months.map((m) => (
                  <tr key={`${m.year}-${m.month}`}>
                    <td className="px-3 py-2 font-semibold text-white">
                      {m.monthLabel}
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      {m.orderCount.toLocaleString("fa-IR")}
                    </td>
                    <td className="px-3 py-2 text-slate-300" dir="ltr">
                      {formatUsd(m.saleUsd)}
                    </td>
                    <td className="px-3 py-2 text-slate-300" dir="ltr">
                      {formatUsd(m.costUsd)}
                    </td>
                    <td
                      className={`px-3 py-2 font-bold ${Number(m.profitUsd) >= 0 ? "text-success" : "text-danger"}`}
                      dir="ltr"
                    >
                      {formatUsd(m.profitUsd)}
                    </td>
                    <td className="px-3 py-2 text-brand-300" dir="ltr">
                      {formatUsd(m.leftoverUsd)}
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

const BUCKET_LABELS: Record<WalletBucket, string> = {
  PRINCIPAL: "اصل سرمایه",
  PROFIT: "سود دلاری",
  CHANGE: "خرد دلاری",
};

/** درخواست مدیر (اصلاح حسابداری) — سه کیف پول جدا: اصل سرمایه (برای خرید
 * مجدد جنس از دبی)، سود دلاری (جدا از سود تومانی)، و خرد دلاری (باقیمانده‌ی
 * گردشده‌ی هر خرید از صراف، چون دلار خرد در ایران خرید‌وفروش نمی‌شود). هر
 * «تسویه‌ی دلاری» قلم خودش این سه کیف را پر می‌کند؛ این فرم برای ثبت دستی
 * (مثلاً خرید عمده‌ی دلار قبل از وصل‌شدن به کالای خاص) است. */
function UsdWalletSection() {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [action, setAction] = useState<"buy" | "spend" | "adjust">("buy");
  const [bucket, setBucket] = useState<WalletBucket>("PRINCIPAL");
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
        bucket,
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
      title="کیف‌های دلاری"
      description="سه کیف پول جدا — اصل سرمایه برای خرید مجدد جنس از دبی، سود دلاری، و خرد دلاری (باقیمانده‌ی گردشده، چون دلار خرد در ایران خرید‌وفروش نمی‌شود)."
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
                label: "اصل سرمایه",
                value: formatUsd(data!.balancesUsd.principal),
                tone:
                  Number(data!.balancesUsd.principal) >= 0
                    ? "success"
                    : "danger",
              },
              {
                label: "سود دلاری",
                value: formatUsd(data!.balancesUsd.profit),
                tone:
                  Number(data!.balancesUsd.profit) >= 0 ? "success" : "danger",
              },
              {
                label: "خرد دلاری",
                value: formatUsd(data!.balancesUsd.change),
                tone:
                  Number(data!.balancesUsd.change) >= 0 ? "success" : "danger",
              },
              { label: "جمع کل", value: formatUsd(data!.totalUsd) },
            ]}
          />
          <div className="grid grid-cols-1 gap-3 rounded-xl border border-white/[0.06] bg-ink-800/40 p-4 sm:grid-cols-5">
            <Field label="کیف پول">
              <Select
                value={bucket}
                onChange={(e) => setBucket(e.target.value as WalletBucket)}
              >
                <option value="PRINCIPAL">اصل سرمایه</option>
                <option value="PROFIT">سود دلاری</option>
                <option value="CHANGE">خرد دلاری</option>
              </Select>
            </Field>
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
            <div className="flex items-end sm:col-span-5">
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
                  <span className="rounded-full bg-white/[0.06] px-2 py-0.5 text-[11px] text-slate-300">
                    {BUCKET_LABELS[tx.bucket]}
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
        description="سود واقعی هر سفارش و روند ماهانه — سینک با مدیریت فروش و سفارش‌ها. سود تومانی (کالای همکار) و سود دلاری (کالای دبی) کاملاً جدا از هم."
      />
      <MonthlyTomanProfitSection />
      <MonthlyUsdProfitSection />
      <UsdWalletSection />
    </div>
  );
}
