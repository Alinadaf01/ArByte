import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileText, Plus, Trash2 } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { Modal } from "@/components/ui/Modal";
import { Field, Input, Textarea } from "@/components/ui/Field";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { EmptyState, ErrorState } from "@/components/ui/Stateviews";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Pagination } from "@/components/ui/Pagination";
import {
  convertProformaToOrder,
  createProforma,
  deleteProforma,
  downloadProformaPdf,
  listProforma,
  searchOrderVariants,
  updateProforma,
  type ProformaItemInput,
  type OrderVariantSearchRow,
} from "@/lib/api";
import { formatPrice, formatJalaliDateTime } from "@/lib/formatters";
import { useToast } from "@/lib/ToastContext";
import { useQueryFilters } from "@/lib/useQueryFilters";
import { PROFORMA_STATUS_LABELS, type ProformaInvoice } from "@/types/proforma";

const PAGE_SIZE = 20;

interface ItemLine {
  key: number;
  variant: OrderVariantSearchRow | null;
  productName: string;
  sku: string;
  unitPrice: string;
  quantity: string;
}

function lineFromItem(
  key: number,
  item: ProformaInvoice["items"][number],
): ItemLine {
  return {
    key,
    variant: item.variant
      ? {
          id: item.variant,
          sku: item.sku,
          name: "",
          productName: item.productName,
          finalPrice: item.unitPrice,
          available: 0,
        }
      : null,
    productName: item.productName,
    sku: item.sku,
    unitPrice: String(item.unitPrice),
    quantity: String(item.quantity),
  };
}

function ProformaForm({
  proforma,
  onClose,
}: {
  proforma: ProformaInvoice | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const nextKeyRef = useRef(1);

  const [companyName, setCompanyName] = useState(proforma?.companyName ?? "");
  const [companyNationalId, setCompanyNationalId] = useState(
    proforma?.companyNationalId ?? "",
  );
  const [companyEconomicCode, setCompanyEconomicCode] = useState(
    proforma?.companyEconomicCode ?? "",
  );
  const [companyRegistrationNumber, setCompanyRegistrationNumber] = useState(
    proforma?.companyRegistrationNumber ?? "",
  );
  const [contactName, setContactName] = useState(proforma?.contactName ?? "");
  const [contactPhone, setContactPhone] = useState(
    proforma?.contactPhone ?? "",
  );
  const [contactAddress, setContactAddress] = useState(
    proforma?.contactAddress ?? "",
  );
  const [note, setNote] = useState(proforma?.note ?? "");
  const [validUntil, setValidUntil] = useState(proforma?.validUntil ?? "");

  const [lines, setLines] = useState<ItemLine[]>(() =>
    proforma ? proforma.items.map((item, i) => lineFromItem(i + 1, item)) : [],
  );
  if (proforma && nextKeyRef.current === 1) {
    nextKeyRef.current = proforma.items.length + 1;
  }

  const [search, setSearch] = useState("");
  const [results, setResults] = useState<OrderVariantSearchRow[]>([]);
  const [searching, setSearching] = useState(false);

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

  function addCatalogLine(row: OrderVariantSearchRow) {
    setLines((prev) => [
      ...prev,
      {
        key: nextKeyRef.current++,
        variant: row,
        productName: `${row.productName}${row.name ? ` · ${row.name}` : ""}`,
        sku: row.sku,
        unitPrice: String(row.finalPrice),
        quantity: "1",
      },
    ]);
    setResults([]);
    setSearch("");
  }

  function addFreeLine() {
    setLines((prev) => [
      ...prev,
      {
        key: nextKeyRef.current++,
        variant: null,
        productName: "",
        sku: "",
        unitPrice: "",
        quantity: "1",
      },
    ]);
  }

  function patchLine(
    key: number,
    field: "productName" | "unitPrice" | "quantity",
    value: string,
  ) {
    setLines((prev) =>
      prev.map((l) => (l.key === key ? { ...l, [field]: value } : l)),
    );
  }

  function removeLine(key: number) {
    setLines((prev) => prev.filter((l) => l.key !== key));
  }

  const subtotal = lines.reduce(
    (sum, l) => sum + (Number(l.unitPrice) || 0) * (Number(l.quantity) || 0),
    0,
  );

  const mutation = useMutation({
    mutationFn: () => {
      const items: ProformaItemInput[] = lines.map((l) => ({
        variantId: l.variant?.id,
        productName: l.productName.trim() || undefined,
        sku: l.sku || undefined,
        unitPrice: Number(l.unitPrice) || 0,
        quantity: Number(l.quantity) || 1,
      }));
      const payload = {
        companyName,
        companyNationalId: companyNationalId || undefined,
        companyEconomicCode: companyEconomicCode || undefined,
        companyRegistrationNumber: companyRegistrationNumber || undefined,
        contactName: contactName || undefined,
        contactPhone: contactPhone || undefined,
        contactAddress: contactAddress || undefined,
        note: note || undefined,
        validUntil: validUntil || undefined,
        items,
      };
      return proforma
        ? updateProforma(proforma.id, payload)
        : createProforma(payload);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["proforma"] });
      toast.showSuccess("پیش‌فاکتور ذخیره شد.");
      onClose();
    },
    onError: (error: unknown) =>
      toast.showError(
        error instanceof Error ? error.message : "ذخیره ناموفق بود.",
      ),
  });

  const hasInvalidLine = lines.some(
    (l) =>
      !l.productName.trim() ||
      !(Number(l.unitPrice) > 0) ||
      !(Number(l.quantity) > 0),
  );
  const canSubmit =
    companyName.trim() !== "" && lines.length > 0 && !hasInvalidLine;

  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="نام شرکت" required>
          <Input
            value={companyName}
            onChange={(e) => setCompanyName(e.target.value)}
          />
        </Field>
        <Field label="شناسه ملی" hint="اختیاری">
          <Input
            dir="ltr"
            value={companyNationalId}
            onChange={(e) => setCompanyNationalId(e.target.value)}
          />
        </Field>
        <Field label="کد اقتصادی" hint="اختیاری">
          <Input
            dir="ltr"
            value={companyEconomicCode}
            onChange={(e) => setCompanyEconomicCode(e.target.value)}
          />
        </Field>
        <Field label="شماره ثبت" hint="اختیاری">
          <Input
            dir="ltr"
            value={companyRegistrationNumber}
            onChange={(e) => setCompanyRegistrationNumber(e.target.value)}
          />
        </Field>
        <Field label="نام رابط" hint="اختیاری">
          <Input
            value={contactName}
            onChange={(e) => setContactName(e.target.value)}
          />
        </Field>
        <Field label="تلفن رابط" hint="اختیاری">
          <Input
            dir="ltr"
            value={contactPhone}
            onChange={(e) => setContactPhone(e.target.value)}
          />
        </Field>
        <Field label="اعتبار پیش‌فاکتور تا" hint="اختیاری">
          <Input
            type="date"
            dir="ltr"
            value={validUntil}
            onChange={(e) => setValidUntil(e.target.value)}
          />
        </Field>
      </div>
      <Field label="آدرس رابط" hint="اختیاری">
        <Textarea
          value={contactAddress}
          onChange={(e) => setContactAddress(e.target.value)}
        />
      </Field>

      <div className="flex flex-col gap-3 border-t border-white/[0.06] pt-4">
        <h3 className="m-0 text-sm font-bold text-white">اقلام</h3>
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
          <Button type="button" variant="secondary" onClick={addFreeLine}>
            <Plus className="size-4" strokeWidth={1.8} />
            قلم آزاد
          </Button>
        </div>
        {results.length > 0 && (
          <ul className="m-0 flex list-none flex-col gap-1.5 rounded-xl border border-white/[0.06] bg-ink-800/40 p-2">
            {results.map((row) => (
              <li key={row.id}>
                <button
                  type="button"
                  onClick={() => addCatalogLine(row)}
                  className="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-start text-sm text-slate-200 hover:bg-white/[0.04]"
                >
                  <span className="min-w-0 truncate">
                    {row.productName}
                    {row.name ? (
                      <span className="text-slate-400"> · {row.name}</span>
                    ) : null}
                  </span>
                  <span className="shrink-0 text-xs text-slate-400">
                    {formatPrice(row.finalPrice)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {lines.length === 0 ? (
          <p className="m-0 text-xs text-slate-500">هنوز قلمی اضافه نشده.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {lines.map((line) => (
              <li
                key={line.key}
                className="grid grid-cols-1 items-center gap-2 rounded-xl border border-white/[0.06] bg-ink-800/40 px-3.5 py-3 sm:grid-cols-[1fr_6rem_8rem_auto]"
              >
                {line.variant ? (
                  <span className="truncate text-sm text-white">
                    {line.productName}
                  </span>
                ) : (
                  <Input
                    placeholder="نام محصول (آزاد)"
                    value={line.productName}
                    onChange={(e) =>
                      patchLine(line.key, "productName", e.target.value)
                    }
                  />
                )}
                <Input
                  type="number"
                  min={1}
                  dir="ltr"
                  value={line.quantity}
                  onChange={(e) =>
                    patchLine(line.key, "quantity", e.target.value)
                  }
                />
                <Input
                  type="number"
                  min={1}
                  dir="ltr"
                  title="قیمت واحد"
                  value={line.unitPrice}
                  onChange={(e) =>
                    patchLine(line.key, "unitPrice", e.target.value)
                  }
                />
                <Button
                  type="button"
                  variant="danger"
                  size="sm"
                  onClick={() => removeLine(line.key)}
                >
                  <Trash2 className="size-4" strokeWidth={1.8} />
                </Button>
              </li>
            ))}
          </ul>
        )}
        {lines.length > 0 && (
          <div className="flex justify-end border-t border-white/[0.06] pt-3 text-sm font-bold text-white">
            جمع کل: {formatPrice(subtotal)}
          </div>
        )}
      </div>

      <Field label="توضیحات" hint="اختیاری — روی PDF نمایش داده می‌شود">
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>

      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onClose}>
          انصراف
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={!canSubmit || mutation.isPending}
          onClick={() => mutation.mutate()}
        >
          {mutation.isPending ? "در حال ذخیره…" : "ذخیره"}
        </Button>
      </div>
    </div>
  );
}

function ConvertForm({
  proforma,
  onDone,
}: {
  proforma: ProformaInvoice;
  onDone: () => void;
}) {
  const navigate = useNavigate();
  const toast = useToast();
  const [mobile, setMobile] = useState("");
  const [recipientName, setRecipientName] = useState(proforma.companyName);
  const [shippingProvince, setShippingProvince] = useState("");
  const [shippingCity, setShippingCity] = useState("");
  const [shippingAddressLine, setShippingAddressLine] = useState(
    proforma.contactAddress,
  );

  const mutation = useMutation({
    mutationFn: () =>
      convertProformaToOrder(proforma.id, {
        mobile,
        recipientName,
        shippingProvince,
        shippingCity,
        shippingAddressLine,
      }),
    onSuccess: (result) => {
      toast.showSuccess("پیش‌فاکتور به سفارش تبدیل شد.");
      navigate(`/orders/${result.orderId}`);
    },
    onError: (error: unknown) =>
      toast.showError(
        error instanceof Error ? error.message : "تبدیل به سفارش ناموفق بود.",
      ),
  });

  const canSubmit =
    /^09\d{9}$/.test(mobile) &&
    recipientName.trim() !== "" &&
    shippingProvince.trim() !== "" &&
    shippingCity.trim() !== "" &&
    shippingAddressLine.trim() !== "";

  return (
    <div className="flex flex-col gap-4">
      <p className="m-0 text-xs text-slate-500">
        اقلام همین پیش‌فاکتور یک سفارش واقعی (فاکتور حقوقی) می‌سازد. آدرس تحویل
        و موبایل مشتری برای ساخت سفارش لازم است.
      </p>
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
      </div>
      <Field label="نشانی کامل" required>
        <Textarea
          value={shippingAddressLine}
          onChange={(e) => setShippingAddressLine(e.target.value)}
        />
      </Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onDone}>
          انصراف
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={!canSubmit || mutation.isPending}
          onClick={() => mutation.mutate()}
        >
          {mutation.isPending ? "در حال ثبت…" : "ثبت سفارش"}
        </Button>
      </div>
    </div>
  );
}

export default function ProformaPage() {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [filters, setFilters] = useQueryFilters({ page: "1", search: "" });
  const page = Number(filters.page) || 1;
  const [editing, setEditing] = useState<ProformaInvoice | "new" | null>(null);
  const [converting, setConverting] = useState<ProformaInvoice | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ProformaInvoice | null>(
    null,
  );
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["proforma", filters],
    queryFn: () =>
      listProforma({
        page,
        pageSize: PAGE_SIZE,
        search: filters.search || undefined,
      }),
  });
  const rows = data?.results ?? [];

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteProforma(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["proforma"] });
      toast.showSuccess("پیش‌فاکتور حذف شد.");
    },
    onError: (error: unknown) =>
      toast.showError(
        error instanceof Error ? error.message : "حذف ناموفق بود.",
      ),
    onSettled: () => setDeleteTarget(null),
  });

  async function download(row: ProformaInvoice) {
    setDownloadingId(row.id);
    try {
      await downloadProformaPdf(row.id, row.number);
    } catch (error) {
      toast.showError(
        error instanceof Error
          ? error.message
          : "دانلود پیش‌فاکتور ناموفق بود.",
      );
    } finally {
      setDownloadingId(null);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="پیش‌فاکتور"
        description="برای مشتری‌های شرکتی — فقط PDF ارسال می‌شود، سفارش واقعی ثبت نمی‌شود مگر با «تبدیل به سفارش»."
        actions={
          <Button onClick={() => setEditing("new")}>+ پیش‌فاکتور جدید</Button>
        }
      />

      <section className="glass-card overflow-hidden p-0">
        <div className="flex flex-wrap items-center gap-3 border-b border-white/[0.06] px-6 py-4">
          <Input
            className="w-64"
            placeholder="جست‌وجوی شماره یا نام شرکت…"
            defaultValue={filters.search}
            onKeyDown={(e) => {
              if (e.key === "Enter")
                setFilters({
                  search: (e.target as HTMLInputElement).value,
                  page: "1",
                });
            }}
            onBlur={(e) => setFilters({ search: e.target.value, page: "1" })}
          />
        </div>

        {isError ? (
          <ErrorState
            description="دریافت پیش‌فاکتورها ناموفق بود."
            onRetry={() => refetch()}
          />
        ) : !isPending && rows.length === 0 ? (
          <EmptyState
            icon={FileText}
            title="پیش‌فاکتوری ثبت نشده"
            description="اولین پیش‌فاکتور را بساز."
          />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[48rem] text-start text-sm">
                <thead>
                  <tr className="border-b border-white/[0.06] text-[11px] text-slate-500">
                    <th className="px-6 py-3 font-medium">شماره</th>
                    <th className="px-4 py-3 font-medium">شرکت</th>
                    <th className="px-4 py-3 font-medium">مبلغ</th>
                    <th className="px-4 py-3 font-medium">وضعیت</th>
                    <th className="px-4 py-3 font-medium">ثبت</th>
                    <th className="px-4 py-3 font-medium">عملیات</th>
                  </tr>
                </thead>
                {isPending ? (
                  <TableSkeleton rows={6} cols={6} />
                ) : (
                  <tbody className="divide-y divide-white/[0.04]">
                    {rows.map((row) => (
                      <tr key={row.id}>
                        <td
                          className="px-6 py-3 font-mono font-bold text-white"
                          dir="ltr"
                        >
                          {row.number}
                        </td>
                        <td className="px-4 py-3 text-slate-300">
                          {row.companyName}
                        </td>
                        <td className="px-4 py-3 text-slate-300">
                          {formatPrice(row.subtotal)}
                        </td>
                        <td className="px-4 py-3">
                          <Chip
                            tone={
                              row.status === "CONVERTED" ? "success" : "neutral"
                            }
                          >
                            {PROFORMA_STATUS_LABELS[row.status]}
                          </Chip>
                        </td>
                        <td className="px-4 py-3 text-[11px] text-slate-500">
                          {formatJalaliDateTime(row.createdAt)}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex flex-wrap gap-1">
                            <button
                              type="button"
                              className="icon-btn"
                              aria-label={`دانلود PDF ${row.number}`}
                              disabled={downloadingId === row.id}
                              onClick={() => download(row)}
                            >
                              <Download className="size-4" />
                            </button>
                            {row.status === "DRAFT" && (
                              <>
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  onClick={() => setEditing(row)}
                                >
                                  ویرایش
                                </Button>
                                <Button
                                  size="sm"
                                  onClick={() => setConverting(row)}
                                >
                                  تبدیل به سفارش
                                </Button>
                                <button
                                  type="button"
                                  className="icon-btn hover:!text-danger"
                                  aria-label={`حذف ${row.number}`}
                                  onClick={() => setDeleteTarget(row)}
                                >
                                  <Trash2 className="size-4" />
                                </button>
                              </>
                            )}
                            {row.status === "CONVERTED" &&
                              row.convertedOrderId && (
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  onClick={() =>
                                    (window.location.href = `/orders/${row.convertedOrderId}`)
                                  }
                                >
                                  مشاهده‌ی سفارش
                                </Button>
                              )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                )}
              </table>
            </div>
            {data && (
              <Pagination
                page={page}
                pageSize={PAGE_SIZE}
                count={data.count}
                onPageChange={(p) => setFilters({ page: String(p) })}
              />
            )}
          </>
        )}
      </section>

      <Modal
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={editing === "new" ? "پیش‌فاکتور جدید" : "ویرایش پیش‌فاکتور"}
      >
        {editing !== null && (
          <ProformaForm
            proforma={editing === "new" ? null : editing}
            onClose={() => setEditing(null)}
          />
        )}
      </Modal>

      <Modal
        open={converting !== null}
        onClose={() => setConverting(null)}
        title="تبدیل پیش‌فاکتور به سفارش"
      >
        {converting !== null && (
          <ConvertForm
            proforma={converting}
            onDone={() => setConverting(null)}
          />
        )}
      </Modal>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="حذف پیش‌فاکتور"
        description={`پیش‌فاکتور «${deleteTarget?.number}» حذف شود؟`}
        confirmLabel="حذف"
        pending={deleteMutation.isPending}
        onConfirm={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
}
