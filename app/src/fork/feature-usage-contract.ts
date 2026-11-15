import type MailspringStore from 'mailspring-store';

export interface FeatureLexicon {
  headerText: string;
  // %1$@ is the quota and %2$@ the period ("week" or "month").
  rechargeText: string;
  // Used instead of rechargeText when the quota never resets (period 'unlimited'). %1$@ is the quota.
  rechargeTextAllTime?: string;
  iconUrl: string;
}

/** Public plugin API shared by the local store and the compatibility export. */
export interface FeatureUsageService extends MailspringStore {
  NoProAccessError: new (message?: string) => Error;
  isUsable(feature: string): boolean;
  markUsedOrUpgrade(feature: string, lexicon: FeatureLexicon): Promise<void>;
  markUsed(feature: string): void;
  displayUpgradeModal(feature: string, lexicon: FeatureLexicon): Promise<void>;
  deactivate(): void;
}
