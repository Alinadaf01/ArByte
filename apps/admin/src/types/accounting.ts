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

export interface UsdItemSettlement {
  purchasePriceUsd: string;
  salePriceUsd: string;
  exchangerTotalUsd: string;
  exchangerRateToman: number;
  profitUsd: string;
  leftoverUsd: string;
  note: string;
}

export type WalletTransactionType = "BUY" | "SPEND" | "ADJUST";
export type WalletBucket = "PRINCIPAL" | "PROFIT" | "CHANGE";

export interface UsdWalletTransaction {
  id: string;
  type: WalletTransactionType;
  typeDisplay: string;
  bucket: WalletBucket;
  bucketDisplay: string;
  deltaUsd: string;
  amountToman: number | null;
  note: string;
  createdAt: string;
}

export interface UsdWalletBalances {
  principal: string;
  profit: string;
  change: string;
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

export interface MonthlyUsdProfitRow {
  year: number;
  month: number;
  monthLabel: string;
  saleUsd: string;
  costUsd: string;
  profitUsd: string;
  leftoverUsd: string;
  marginPercent: number;
  orderCount: number;
}
