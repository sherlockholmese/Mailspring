import MailspringStore from 'mailspring-store';
import type { FeatureLexicon, FeatureUsageService } from './feature-usage-contract';

class NoProAccessError extends Error {}

/** Local features have no subscription quotas or cloud usage reporting. */
export class LocalFeatureUsageStore extends MailspringStore implements FeatureUsageService {
  NoProAccessError = NoProAccessError;

  isUsable(_feature: string) {
    return true;
  }

  async markUsedOrUpgrade(_feature: string, _lexicon: FeatureLexicon): Promise<void> {}

  markUsed(_feature: string) {}

  async displayUpgradeModal(_feature: string, _lexicon: FeatureLexicon): Promise<void> {
    throw new NoProAccessError(
      'Mailspring cloud subscriptions are not available in BetterMailspring.'
    );
  }

  deactivate() {
    this.stopListeningToAll();
  }
}

export const FeatureUsageStore: FeatureUsageService = new LocalFeatureUsageStore();
