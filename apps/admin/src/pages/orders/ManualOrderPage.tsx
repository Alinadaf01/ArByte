import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select, Switch, Textarea } from "@/components/ui/Field";
import {
  createManualOrder,
  createUsdPresaleOrder,
  searchOrderVariants,
  type OrderVariantSearchRow,
} from "@/lib/api";
import { formatPrice } from "@/lib/formatters";
import { useToast } from "@/lib/ToastContext";
import { PAYMENT_PLAN_LABELS, type PaymentPlan } from "@/types/order";

interface OrderLine {
  variant: OrderVariantSearchRow;
  quantity: number;
  // درخواست مدیر — قیمت واحد همین واحدِ فیزیکی، پیش‌فرض از کاتالوگ ولی
  // قابل‌ویرایش (وضعیت بهتر/بدتر از نمونه‌ی عمومی = قیمت فرق می‌کند).
  unitPrice: string;
  grade: string;
  batteryHealthPercent: string;
  batteryCycleCount: string;
  storageHealthPercent: string;
}

interface DiscountLineForm {
  key: number;
  label: string;
  amount: string;
}

/**
 * برای سفارش‌هایی که در واتس‌اپ/تلفن نهایی شده‌اند — ثبت مستقیم از پنل،
 * بدون نیاز به ایمپرسونیت/چک‌اوت مشتری (که عمداً برای جلوگیری از سوءاستفاده
 * مسدود است، ر.ک. apps/users/permissions.py's IsNotImpersonating).
 */
export default function ManualOrderPage() {
  const navigate = useNavigate();
  const toast = useToast();

  // درخواست مدیر — پیش‌فروش دلاری (مثلاً لپ‌تاپ آکبند با قیمت دلاری توافق‌شده
  // با مشتری)؛ فیلدهای مشتری/تحویل مشترک‌اند، بقیه‌ی فرم کاملاً جداست.
  const [isUsdPresale, setIsUsdPresale] = useState(false);

  const [mobile, setMobile] = useState("");
  const [recipientName, setRecipientName] = useState("");
  const [shippingProvince, setShippingProvince] = useState("");
  const [shippingCity, setShippingCity] = useState("");
  const [shippingAddressLine, setShippingAddressLine] = useState("");
  const [shippingPostalCode, setShippingPostalCode] = useState("");
  const [paymentPlan, setPaymentPlan] = useState<PaymentPlan>("BANK_TRANSFER");
  const [markPaid, setMarkPaid] = useState(false);

  const [search, setSearch] = useState("");
  const [results, setResults] = useState<OrderVariantSearchRow[]>([]);
  const [searching, setSearching] = useState(false);
  const [lines, setLines] = useState<OrderLine[]>([]);
  const [discountLines, setDiscountLines] = useState<DiscountLineForm[]>([]);
  // useRef نه useState — کلید باید همان لحظه (قبل از رندر بعدی) یکتا شود؛
  // دو کلیک سریع روی «افزودن» با useState closure بسته‌ی هر دو handler را
  // روی همان nextDiscountKey قدیمی می‌دید و دو ردیف هم‌کلید می‌ساخت که
  // ویرایش هرکدام، دیگری را هم تغییر می‌داد (کلید تکراری در map/patch).
  const nextDiscountKeyRef = useRef(1);

  async function runSearch() {
    if (!search.trim()) {
      setResults([]);
      return;
    }
    setSearching(true);
    try {
      setResults(await searchOrderVariants(search.trim()));
    } catch (error) {
      toast.showError(
        error instanceof Error ? error.message : "جست‌وجوی محصول ناموفق بود.",
      );
    } finally {
      setSearching(false);
    }
  }

  function addLine(variant: OrderVariantSearchRow) {
    setLines((prev) => {
      if (prev.some((l) => l.variant.id === variant.id)) return prev;
      return [
        ...prev,
        {
          variant,
          quantity: 1,
          unitPrice: String(variant.finalPrice),
          grade: "",
          batteryHealthPercent: "",
          batteryCycleCount: "",
          storageHealthPercent: "",
        },
      ];
    });
    setResults([]);
    setSearch("");
  }

  function setQuantity(variantId: string, quantity: number) {
    setLines((prev) =>
      prev.map((l) =>
        l.variant.id === variantId
          ? { ...l, quantity: Math.max(1, quantity) }
          : l,
      ),
    );
  }

  function patchLine(
    variantId: string,
    field: keyof Omit<OrderLine, "variant" | "quantity">,
    value: string,
  ) {
    setLines((prev) =>
      prev.map((l) =>
        l.variant.id === variantId ? { ...l, [field]: value } : l,
      ),
    );
  }

  function removeLine(variantId: string) {
    setLines((prev) => prev.filter((l) => l.variant.id !== variantId));
  }

  function addDiscountLine() {
    const key = nextDiscountKeyRef.current++;
    setDiscountLines((prev) => [...prev, { key, label: "", amount: "" }]);
  }

  function patchDiscountLine(
    key: number,
    field: "label" | "amount",
    value: string,
  ) {
    setDiscountLines((prev) =>
      prev.map((d) => (d.key === key ? { ...d, [field]: value } : d)),
    );
  }

  function removeDiscountLine(key: number) {
    setDiscountLines((prev) => prev.filter((d) => d.key !== key));
  }

  const subtotal = lines.reduce(
    (sum, l) => sum + (Number(l.unitPrice) || 0) * l.quantity,
    0,
  );
  const discountTotal = discountLines.reduce(
    (sum, d) => sum + (Number(d.amount) || 0),
    0,
  );
  const total = Math.max(subtotal - discountTotal, 0);

  const mutation = useMutation({
    mutationFn: () =>
      createManualOrder({
        mobile,
        recipientName,
        shippingProvince,
        shippingCity,
        shippingAddressLine,
        shippingPostalCode: shippingPostalCode || undefined,
        items: lines.map((l) => ({
          variantId: l.variant.id,
          quantity: l.quantity,
          unitPrice: Number(l.unitPrice) || undefined,
          grade: l.grade.trim() || undefined,
          batteryHealthPercent: l.batteryHealthPercent
            ? Number(l.batteryHealthPercent)
            : undefined,
          batteryCycleCount: l.batteryCycleCount
            ? Number(l.batteryCycleCount)
            : undefined,
          storageHealthPercent: l.storageHealthPercent
            ? Number(l.storageHealthPercent)
            : undefined,
        })),
        paymentPlan,
        markPaid,
        discountLines: discountLines
          .filter((d) => d.label.trim() && Number(d.amount) > 0)
          .map((d) => ({ label: d.label.trim(), amount: Number(d.amount) })),
      }),
    onSuccess: (order) => {
      toast.showSuccess("سفارش ثبت شد.");
      navigate(`/orders/${order.id}`);
    },
    onError: (error: unknown) =>
      toast.showError(
        error instanceof Error ? error.message : "ثبت سفارش ناموفق بود.",
      ),
  });

  // ---------- پیش‌فروش دلاری ----------
  const [usdSearch, setUsdSearch] = useState("");
  const [usdResults, setUsdResults] = useState<OrderVariantSearchRow[]>([]);
  const [usdSearching, setUsdSearching] = useState(false);
  const [usdVariant, setUsdVariant] = useState<OrderVariantSearchRow | null>(
    null,
  );
  const [priceUsd, setPriceUsd] = useState("");
  const [initialPaymentUsd, setInitialPaymentUsd] = useState("");
  const [initialFxRateToman, setInitialFxRateToman] = useState("");

  async function runUsdSearch() {
    if (!usdSearch.trim()) {
      setUsdResults([]);
      return;
    }
    setUsdSearching(true);
    try {
      setUsdResults(await searchOrderVariants(usdSearch.trim()));
    } catch (error) {
      toast.showError(
        error instanceof Error ? error.message : "جست‌وجوی محصول ناموفق بود.",
      );
    } finally {
      setUsdSearching(false);
    }
  }

  function pickUsdVariant(row: OrderVariantSearchRow) {
    setUsdVariant(row);
    setUsdResults([]);
    setUsdSearch("");
  }

  const initialAmountToman =
    (Number(initialPaymentUsd) || 0) * (Number(initialFxRateToman) || 0);

  const usdMutation = useMutation({
    mutationFn: () =>
      createUsdPresaleOrder({
        mobile,
        recipientName,
        shippingProvince,
        shippingCity,
        shippingAddressLine,
        shippingPostalCode: shippingPostalCode || undefined,
        variantId: usdVariant!.id,
        priceUsd,
        initialPaymentUsd,
        initialFxRateToman: Number(initialFxRateToman),
      }),
    onSuccess: (order) => {
      toast.showSuccess("سفارش پیش‌فروش دلاری ثبت شد.");
      navigate(`/orders/${order.id}`);
    },
    onError: (error: unknown) =>
      toast.showError(
        error instanceof Error
          ? error.message
          : "ثبت سفارش پیش‌فروش دلاری ناموفق بود.",
      ),
  });

  const usdCanSubmit =
    /^09\d{9}$/.test(mobile) &&
    recipientName.trim() !== "" &&
    shippingProvince.trim() !== "" &&
    shippingCity.trim() !== "" &&
    shippingAddressLine.trim() !== "" &&
    !!usdVariant &&
    Number(priceUsd) > 0 &&
    Number(initialPaymentUsd) > 0 &&
    Number(initialPaymentUsd) <= Number(priceUsd) &&
    Number(initialFxRateToman) > 0;

  const hasInvalidDiscountLine = discountLines.some(
    (d) => !d.label.trim() || !(Number(d.amount) > 0),
  );
  const hasInvalidLine = lines.some((l) => !(Number(l.unitPrice) > 0));

  const canSubmit =
    /^09\d{9}$/.test(mobile) &&
    recipientName.trim() &&
    shippingProvince.trim() &&
    shippingCity.trim() &&
    shippingAddressLine.trim() &&
    lines.length > 0 &&
    !hasInvalidLine &&
    !hasInvalidDiscountLine &&
    discountTotal <= subtotal;

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="ثبت سفارش دستی"
        description="برای سفارش‌هایی که در واتس‌اپ/تلفن با مشتری نهایی شده — بدون نیاز به ورود مشتری به سایت."
      />

      <div className="flex gap-2">
        <Button
          type="button"
          variant={isUsdPresale ? "secondary" : "primary"}
          size="sm"
          onClick={() => setIsUsdPresale(false)}
        >
          سفارش معمولی
        </Button>
        <Button
          type="button"
          variant={isUsdPresale ? "primary" : "secondary"}
          size="sm"
          onClick={() => setIsUsdPresale(true)}
        >
          پیش‌فروش دلاری
        </Button>
      </div>

      <section className="glass-card flex flex-col gap-4 p-6">
        <h2 className="m-0 text-sm font-bold text-white">مشتری و تحویل</h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="موبایل مشتری" required>
            <Input
              dir="ltr"
              placeholder="09xxxxxxxxx"
              value={mobile}
              onChange={(e) => setMobile(e.target.value.trim())}
            />
          </Field>
          <Field label="نام گیرنده" required>
            <Input
              value={recipientName}
              onChange={(e) => setRecipientName(e.target.value)}
            />
          </Field>
          <Field label="استان" required>
            <Input
              value={shippingProvince}
              onChange={(e) => setShippingProvince(e.target.value)}
            />
          </Field>
          <Field label="شهر" required>
            <Input
              value={shippingCity}
              onChange={(e) => setShippingCity(e.target.value)}
            />
          </Field>
          <Field label="کد پستی" hint="اختیاری">
            <Input
              dir="ltr"
              value={shippingPostalCode}
              onChange={(e) => setShippingPostalCode(e.target.value)}
            />
          </Field>
        </div>
        <Field label="نشانی کامل" required>
          <Textarea
            value={shippingAddressLine}
            onChange={(e) => setShippingAddressLine(e.target.value)}
          />
        </Field>
      </section>

      {isUsdPresale ? (
        <section className="glass-card flex flex-col gap-4 p-6">
          <h2 className="m-0 text-sm font-bold text-white">پیش‌فروش دلاری</h2>
          <p className="m-0 text-xs text-slate-500">
            قیمت کل با مشتری دلاری توافق شده (مثلاً لپ‌تاپ آکبند که هنوز
            نرسیده)؛ ریت تومانی قطعی هر قسط موقع دریافت همان قسط ثبت می‌شود —
            چون نرخ دلار موقع رسیدن بار هنوز معلوم نیست.
          </p>
          <div className="flex gap-2">
            <Input
              placeholder="جست‌وجوی محصول با نام یا SKU…"
              value={usdSearch}
              onChange={(e) => setUsdSearch(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && runUsdSearch()}
            />
            <Button
              type="button"
              variant="secondary"
              disabled={usdSearching}
              onClick={runUsdSearch}
            >
              {usdSearching ? "در حال جست‌وجو…" : "جست‌وجو"}
            </Button>
          </div>
          {usdResults.length > 0 && (
            <ul className="m-0 flex list-none flex-col gap-1.5 rounded-xl border border-white/[0.06] bg-ink-800/40 p-2">
              {usdResults.map((row) => (
                <li key={row.id}>
                  <button
                    type="button"
                    onClick={() => pickUsdVariant(row)}
                    className="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-start text-sm text-slate-200 hover:bg-white/[0.04]"
                  >
                    <span className="min-w-0 truncate">
                      {row.productName}
                      {row.name ? (
                        <span className="text-slate-400"> · {row.name}</span>
                      ) : null}
                    </span>
                    <span className="shrink-0 text-xs text-slate-400" dir="ltr">
                      SKU {row.sku}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {usdVariant && (
            <div className="rounded-xl border border-brand-400/30 bg-brand-400/5 px-3.5 py-3 text-sm text-white">
              محصول انتخاب‌شده: {usdVariant.productName}
              {usdVariant.name ? (
                <span className="text-slate-400"> · {usdVariant.name}</span>
              ) : null}
              <span className="ms-2 text-xs text-slate-400" dir="ltr">
                {usdVariant.sku}
              </span>
            </div>
          )}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Field label="قیمت کل (دلار)" required>
              <Input
                type="number"
                min={1}
                dir="ltr"
                value={priceUsd}
                onChange={(e) => setPriceUsd(e.target.value)}
              />
            </Field>
            <Field label="پرداخت اولیه (دلار)" required>
              <Input
                type="number"
                min={1}
                dir="ltr"
                value={initialPaymentUsd}
                onChange={(e) => setInitialPaymentUsd(e.target.value)}
              />
            </Field>
            <Field label="نرخ تبدیل همین لحظه (تومان)" required>
              <Input
                type="number"
                min={1}
                dir="ltr"
                value={initialFxRateToman}
                onChange={(e) => setInitialFxRateToman(e.target.value)}
              />
            </Field>
          </div>
          {Number(priceUsd) > 0 &&
            Number(initialPaymentUsd) > Number(priceUsd) && (
              <p className="m-0 text-xs text-danger">
                پرداخت اولیه نمی‌تواند از قیمت کل بیشتر باشد.
              </p>
            )}
          {initialAmountToman > 0 && (
            <div className="flex justify-between border-t border-white/[0.06] pt-3 text-sm">
              <span className="text-slate-400">معادل تومانی همین قسط</span>
              <span className="font-bold text-white">
                {formatPrice(Math.round(initialAmountToman))}
              </span>
            </div>
          )}
        </section>
      ) : (
        <>
          <section className="glass-card flex flex-col gap-4 p-6">
            <h2 className="m-0 text-sm font-bold text-white">اقلام سفارش</h2>
            <div className="flex gap-2">
              <Input
                placeholder="جست‌وجوی محصول با نام یا SKU…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && runSearch()}
              />
              <Button
                type="button"
                variant="secondary"
                disabled={searching}
                onClick={runSearch}
              >
                {searching ? "در حال جست‌وجو…" : "جست‌وجو"}
              </Button>
            </div>

            {results.length > 0 && (
              <ul className="m-0 flex list-none flex-col gap-1.5 rounded-xl border border-white/[0.06] bg-ink-800/40 p-2">
                {results.map((row) => (
                  <li key={row.id}>
                    <button
                      type="button"
                      onClick={() => addLine(row)}
                      className="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-start text-sm text-slate-200 hover:bg-white/[0.04]"
                    >
                      <span className="min-w-0 truncate">
                        {row.productName}
                        {row.name ? (
                          <span className="text-slate-400"> · {row.name}</span>
                        ) : null}
                      </span>
                      <span className="shrink-0 text-xs text-slate-400">
                        {formatPrice(row.finalPrice)} · موجودی{" "}
                        {row.available.toLocaleString("fa-IR")}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}

            {lines.length === 0 ? (
              <p className="m-0 text-xs text-slate-500">
                هنوز قلمی اضافه نشده — از جست‌وجوی بالا محصول را انتخاب کنید.
              </p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {lines.map((line) => (
                  <li
                    key={line.variant.id}
                    className="flex flex-col gap-2.5 rounded-xl border border-white/[0.06] bg-ink-800/40 px-3.5 py-3"
                  >
                    <div className="grid grid-cols-1 items-center gap-2 sm:grid-cols-[1fr_6rem_8rem_auto]">
                      <div className="min-w-0">
                        <p className="m-0 truncate text-sm text-white">
                          {line.variant.productName}
                          {line.variant.name ? (
                            <span className="text-slate-400">
                              {" "}
                              · {line.variant.name}
                            </span>
                          ) : null}
                        </p>
                        <p className="m-0 text-[11px] text-slate-500" dir="ltr">
                          {line.variant.sku} · موجودی{" "}
                          {line.variant.available.toLocaleString("fa-IR")}
                        </p>
                      </div>
                      <Input
                        type="number"
                        min={1}
                        dir="ltr"
                        value={line.quantity}
                        onChange={(e) =>
                          setQuantity(line.variant.id, Number(e.target.value))
                        }
                      />
                      <Input
                        type="number"
                        min={1}
                        dir="ltr"
                        title="قیمت واحد — قابل‌ویرایش، پیش‌فرض از کاتالوگ"
                        value={line.unitPrice}
                        onChange={(e) =>
                          patchLine(
                            line.variant.id,
                            "unitPrice",
                            e.target.value,
                          )
                        }
                      />
                      <Button
                        type="button"
                        variant="danger"
                        size="sm"
                        onClick={() => removeLine(line.variant.id)}
                      >
                        <Trash2 className="size-4" strokeWidth={1.8} />
                      </Button>
                    </div>

                    {/* درخواست مدیر — وضعیت واقعی همین واحد (نه نمونه‌ی عمومی
                    محصول)؛ اختیاری، روی فاکتور ریز زیر عنوان محصول می‌آید. */}
                    <div className="grid grid-cols-2 gap-1.5 border-t border-white/[0.04] pt-2.5 sm:grid-cols-4">
                      <Input
                        className="!h-8 !text-xs"
                        placeholder="گرید (مثلاً A+)"
                        value={line.grade}
                        onChange={(e) =>
                          patchLine(line.variant.id, "grade", e.target.value)
                        }
                      />
                      <Input
                        className="!h-8 !text-xs"
                        type="number"
                        min={0}
                        max={100}
                        dir="ltr"
                        placeholder="سلامت باتری ٪"
                        value={line.batteryHealthPercent}
                        onChange={(e) =>
                          patchLine(
                            line.variant.id,
                            "batteryHealthPercent",
                            e.target.value,
                          )
                        }
                      />
                      <Input
                        className="!h-8 !text-xs"
                        type="number"
                        min={0}
                        dir="ltr"
                        placeholder="سایکل باتری"
                        value={line.batteryCycleCount}
                        onChange={(e) =>
                          patchLine(
                            line.variant.id,
                            "batteryCycleCount",
                            e.target.value,
                          )
                        }
                      />
                      <Input
                        className="!h-8 !text-xs"
                        type="number"
                        min={0}
                        max={100}
                        dir="ltr"
                        placeholder="سلامت هارد ٪"
                        value={line.storageHealthPercent}
                        onChange={(e) =>
                          patchLine(
                            line.variant.id,
                            "storageHealthPercent",
                            e.target.value,
                          )
                        }
                      />
                    </div>

                    <div className="flex justify-end text-xs text-slate-400">
                      جمع این قلم:{" "}
                      <span className="ms-1 font-semibold text-white">
                        {formatPrice(
                          (Number(line.unitPrice) || 0) * line.quantity,
                        )}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            )}

            {lines.length > 0 && (
              <div className="flex justify-end border-t border-white/[0.06] pt-3 text-sm font-bold text-white">
                جمع جزء: {formatPrice(subtotal)}
              </div>
            )}
          </section>

          <section className="glass-card flex flex-col gap-4 p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="m-0 text-sm font-bold text-white">
                تخفیف‌ها و اشانتیون
              </h2>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={addDiscountLine}
              >
                <Plus className="size-4" strokeWidth={1.8} />
                افزودن ردیف تخفیف
              </Button>
            </div>
            <p className="m-0 text-xs text-slate-500">
              برای کیف/لوازم اشانتیون: خودِ کالا را مثل یک قلم عادی با قیمت کامل
              بالا اضافه کن، بعد همین‌جا یک ردیف تخفیف هم‌ارزش با برچسب «تخفیف
              بابت کیف اشانتیون» بزن — مشتری روی فاکتور هم ارزش کالای هدیه و هم
              تخفیفش را جدا می‌بیند. برای تخفیف نقدی هم یک ردیف دیگر (مثلاً
              «تخفیف نقدی») اضافه کن؛ چند ردیف هم‌زمان مجاز است.
            </p>
            {discountLines.length === 0 ? (
              <p className="m-0 text-xs text-slate-500">تخفیفی ثبت نشده.</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {discountLines.map((d) => (
                  <li
                    key={d.key}
                    className="grid grid-cols-1 items-center gap-2 sm:grid-cols-[1fr_10rem_auto]"
                  >
                    <Input
                      placeholder="برچسب تخفیف — مثلاً «تخفیف بابت کیف اشانتیون»"
                      value={d.label}
                      onChange={(e) =>
                        patchDiscountLine(d.key, "label", e.target.value)
                      }
                    />
                    <Input
                      type="number"
                      min={1}
                      dir="ltr"
                      placeholder="مبلغ (تومان)"
                      value={d.amount}
                      onChange={(e) =>
                        patchDiscountLine(d.key, "amount", e.target.value)
                      }
                    />
                    <Button
                      type="button"
                      variant="danger"
                      size="sm"
                      onClick={() => removeDiscountLine(d.key)}
                    >
                      <Trash2 className="size-4" strokeWidth={1.8} />
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            {lines.length > 0 && (
              <div className="flex flex-col gap-1 border-t border-white/[0.06] pt-3 text-sm">
                <div className="flex justify-between text-slate-400">
                  <span>جمع جزء</span>
                  <span>{formatPrice(subtotal)}</span>
                </div>
                {discountTotal > 0 && (
                  <div className="flex justify-between text-slate-400">
                    <span>مجموع تخفیف‌ها</span>
                    <span>-{formatPrice(discountTotal)}</span>
                  </div>
                )}
                <div className="flex justify-between text-base font-bold text-white">
                  <span>مبلغ نهایی</span>
                  <span>{formatPrice(total)}</span>
                </div>
                {discountTotal > subtotal && (
                  <p className="m-0 text-xs text-danger">
                    مجموع تخفیف‌ها نمی‌تواند از جمع سفارش بیشتر باشد.
                  </p>
                )}
              </div>
            )}
          </section>

          <section className="glass-card flex flex-col gap-4 p-6">
            <h2 className="m-0 text-sm font-bold text-white">پرداخت</h2>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field label="روش پرداخت">
                <Select
                  value={paymentPlan}
                  onChange={(e) =>
                    setPaymentPlan(e.target.value as PaymentPlan)
                  }
                >
                  {(
                    Object.entries(PAYMENT_PLAN_LABELS) as [
                      PaymentPlan,
                      string,
                    ][]
                  ).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </Select>
              </Field>
              <div className="flex items-end pb-2.5">
                <Switch
                  checked={markPaid}
                  onChange={setMarkPaid}
                  label="قبلاً پرداخت شده — مستقیم به‌عنوان پرداخت‌شده ثبت شود"
                />
              </div>
            </div>
          </section>
        </>
      )}

      <div className="flex justify-end">
        {isUsdPresale ? (
          <Button
            disabled={!usdCanSubmit || usdMutation.isPending}
            onClick={() => usdMutation.mutate()}
          >
            {usdMutation.isPending ? "در حال ثبت…" : "ثبت سفارش پیش‌فروش"}
          </Button>
        ) : (
          <Button
            disabled={!canSubmit || mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            {mutation.isPending ? "در حال ثبت…" : "ثبت سفارش"}
          </Button>
        )}
      </div>
    </div>
  );
}
