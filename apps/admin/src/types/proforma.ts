export type ProformaStatus = "DRAFT" | "CONVERTED";

export interface ProformaItem {
  id: number;
  variant: string | null;
  productName: string;
  sku: string;
  unitPrice: number;
  quantity: number;
  finalPrice: number;
}

export interface ProformaInvoice {
  id: string;
  number: string;
  companyName: string;
  companyNationalId: string;
  companyEconomicCode: string;
  companyRegistrationNumber: string;
  contactName: string;
  contactPhone: string;
  contactAddress: string;
  note: string;
  validUntil: string | null;
  status: ProformaStatus;
  statusDisplay: string;
  convertedOrderId: string | null;
  items: ProformaItem[];
  subtotal: number;
  createdAt: string;
  updatedAt: string;
}

export const PROFORMA_STATUS_LABELS: Record<ProformaStatus, string> = {
  DRAFT: "پیش‌نویس",
  CONVERTED: "تبدیل به سفارش شد",
};
