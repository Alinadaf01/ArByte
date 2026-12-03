import { ORDER_STATUS_DB_TO_KEY, orderStatusLabel } from "@arbyte/contracts";
import type { OrderItemCost, UsdItemSettlement } from "@/types/accounting";

/** F-01 §۳ — نه وضعیت آربایت، عیناً apps/orders/models.py (UPPER_SNAKE). */
export type OrderStatus = keyof typeof ORDER_STATUS_DB_TO_KEY;

export const ORDER_STATUSES = Object.keys(
  ORDER_STATUS_DB_TO_KEY,
) as OrderStatus[];

/** برچسب‌ها از packages/contracts (enum-labels مشترک با فروشگاه)، نه کپی محلی. */
export const statusLabel = (status: string) => orderStatusLabel(status);

export const STATUS_TONE: Record<
  OrderStatus,
  "brand" | "success" | "warning" | "danger" | "neutral"
> = {
  PENDING: "neutral",
  AWAITING_PAYMENT: "warning",
  PAYMENT_REVIEW: "warning",
  PAID: "brand",
  PROCESSING: "brand",
  READY_TO_SHIP: "brand",
  SHIPPED: "success",
  DELIVERED: "success",
  CANCELLED: "danger",
};

export interface OrderUnit {
  id: number;
  serialNumber: string | null;
  keyboardSerialNumber: string | null;
  certificateId: string;
  warrantyMonthsOverride: number | null;
  testPeriodDaysOverride: number | null;
}

export interface OrderItem {
  id: number;
  variant: number | null;
  productName: string;
  variantName: string | null;
  sku: string;
  price: number;
  quantity: number;
  discount: number;
  subtotal: number;
  finalPrice: number;
  units: OrderUnit[];
  grade: string;
  batteryHealthPercent: number | null;
  batteryCycleCount: number | null;
  storageHealthPercent: number | null;
  cost: OrderItemCost | null;
  usdSettlement: UsdItemSettlement | null;
}

export type ReceiptStatus = "PENDING" | "APPROVED" | "REJECTED";

export interface OrderReceipt {
  id: number;
  amount: number;
  status: ReceiptStatus;
  uploadedAt: string;
  reviewedAt: string | null;
  rejectionReason: string | null;
  fileUrl: string;
}

export interface OrderPayment {
  id: number;
  method: string;
  provider: string;
  gateway: string | null;
  amount: number;
  status: string;
  providerRef: string | null;
  paidAt: string | null;
  failureReason: string;
  bale: OrderBaleSession | null;
  createdAt: string;
  receipts: OrderReceipt[];
}

/** AUDIT-3 — آخرین جلسه‌ی پرداخت در بله (بدون توکن/chat_id). */
export interface OrderBaleSession {
  status: string;
  providerPaymentChargeId: string | null;
  amountRial: number;
  createdAt: string;
  paidAt: string | null;
  failureReason: string;
}

export type PaymentPlan = "ONLINE" | "BANK_TRANSFER" | "COMBINED";

export interface PaymentBreakdown {
  plan: PaymentPlan;
  total: number;
  paid: number;
  remaining: number;
  onlinePaid: number;
  bankPaid: number;
}

export interface OrderShipment {
  provider: string;
  cost: number;
  trackingNumber: string | null;
  trackingUrl: string | null;
  shippedAt: string | null;
  deliveredAt: string | null;
}

export interface OrderStatusLog {
  fromStatus: string | null;
  toStatus: string;
  note: string | null;
  changedBy: string | null;
  createdAt: string;
}

export interface OrderDiscountLine {
  id: number;
  label: string;
  amount: number;
}

/** درخواست مدیر — پیش‌فروش دلاری؛ amount_usd/amount_toman به‌صورت رشته
 * می‌آیند (DRF DecimalField)، برای جلوگیری از خطای اعشار جمع نمی‌شوند. */
export interface UsdPayment {
  id: number;
  amountUsd: string;
  fxRateToman: number;
  amountToman: number;
  note: string;
  createdAt: string;
}

export interface AdminOrder {
  id: string;
  orderNumber: string;
  user: number;
  userPhone: string | null;
  status: OrderStatus;
  paymentStatus: string;
  paymentPlan: PaymentPlan;
  paymentBreakdown: PaymentBreakdown;
  shippingRecipientName: string;
  shippingMobile: string;
  shippingProvince: string;
  shippingCity: string;
  shippingAddressLine: string;
  shippingPostalCode: string | null;
  shippingMethodName: string;
  invoiceType: "PERSONAL" | "CORPORATE";
  companyName: string | null;
  nationalId: string | null;
  economicCode: string | null;
  registrationNumber: string | null;
  subtotal: number;
  discountTotal: number;
  discountLines: OrderDiscountLine[];
  priceUsd: string | null;
  usdPayments: UsdPayment[];
  usdPaidTotal: string | null;
  usdOutstanding: string | null;
  usdSettled: boolean | null;
  shippingCost: number;
  finalTotal: number;
  cancelReason: string | null;
  items: OrderItem[];
  payments: OrderPayment[];
  shipment: OrderShipment | null;
  statusHistory: OrderStatusLog[];
  allowedTransitions: OrderStatus[];
  missingSerialItemIds: number[];
  createdAt: string;
  updatedAt: string;
  paidAt: string | null;
  shippedAt: string | null;
  deliveredAt: string | null;
}

export const PAYMENT_METHOD_LABELS: Record<string, string> = {
  GATEWAY: "پرداخت آنلاین (بله)",
  MANUAL_CARD_TO_CARD: "واریز مستقیم",
};

export const PAYMENT_PLAN_LABELS: Record<PaymentPlan, string> = {
  ONLINE: "پرداخت آنلاین",
  BANK_TRANSFER: "واریز مستقیم به حساب",
  COMBINED: "پرداخت ترکیبی",
};

export const BALE_SESSION_STATUS_LABELS: Record<string, string> = {
  CREATED: "لینک ساخته شد",
  INVOICE_SENT: "فاکتور در بله ارسال شد",
  PRECHECKOUT_OK: "در حال پرداخت",
  PAID: "پرداخت شد",
  FAILED: "ناموفق",
  EXPIRED: "منقضی",
  NEEDS_REVIEW: "نیازمند بررسی",
};

export const PAYMENT_STATUS_LABELS: Record<string, string> = {
  UNPAID: "در انتظار پرداخت",
  RECEIPT_UPLOADED: "رسید ارسال شده",
  UNDER_REVIEW: "در حال بررسی",
  CONFIRMED: "تأیید شده",
  PARTIALLY_PAID: "پرداخت بخشی",
  FAILED: "ناموفق",
  VOID: "باطل",
};

export const RECEIPT_STATUS_LABELS: Record<ReceiptStatus, string> = {
  PENDING: "در انتظار بررسی",
  APPROVED: "تأییدشده",
  REJECTED: "ردشده",
};
