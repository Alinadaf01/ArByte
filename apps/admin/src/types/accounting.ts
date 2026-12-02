export type CostCurrency = "USD" | "TOMAN";

export interface OrderItemCost {
  currency: CostCurrency;
  costUsd: string | null;
  shippingCostUsd: string | null;
  fxRateToman: number | null;
  costToman: number | null;
  totalCostToman: number;
  profitToman: number;
  supplierNote: string;
}

export type WalletTransactionType = "BUY" | "SPEND" | "ADJUST";

export interface UsdWalletTransaction {
  id: string;
  type: WalletTransactionType;
  typeDisplay: string;
  deltaUsd: string;
  amountToman: number | null;
  note: string;
  createdAt: string;
}

export interface MonthlyProfitRow {
  year: number;
  month: number;
  monthLabel: string;
  revenueToman: number;
  costToman: number;
  profitToman: number;
  marginPercent: number;
  orderCount: number;
}
