import { z } from 'zod';
import { AccountStore, DatabaseStore, Message } from 'mailspring-exports';
import {
  allowedMessages,
  checkAccountAccess,
  getAllowedAccountIds,
  isMessageVisible,
} from './mcp-access-control';

const OPEN_TRACKING_ID = 'open-tracking';

interface LocalToolOverride {
  description: string;
  schema: z.ZodRawShape;
  handler: (args: any) => Promise<{ content: { type: 'text'; text: string }[]; isError?: boolean }>;
}

interface OpenTrackingMetadata {
  uid: string;
  open_count: number;
  open_data: { recipient: string; timestamp: number }[];
}

function messageTrackingSummary(message: Message) {
  const openMeta = message.metadataForPluginId(OPEN_TRACKING_ID) as OpenTrackingMetadata | null;

  const opens = openMeta
    ? {
        count: openMeta.open_count || 0,
        events: (openMeta.open_data || []).map((o) => ({
          recipient: o.recipient,
          timestamp: o.timestamp,
        })),
      }
    : null;

  return { opens };
}

function textResult(data: any) {
  return { content: [{ type: 'text' as const, text: JSON.stringify(data, null, 2) }] };
}

function errorResult(message: string) {
  return {
    content: [{ type: 'text' as const, text: JSON.stringify({ error: message }) }],
    isError: true,
  };
}

const historicalTools = new Map<string, LocalToolOverride>([
  [
    'get_message_tracking',
    {
      description:
        'Get locally stored historical read receipts for a single sent message: total open count and per-recipient open timestamps. New messages are not tracked.',
      schema: { messageId: z.string().describe('The message ID') },
      handler: async ({ messageId }) => {
        const message = await DatabaseStore.find<Message>(Message, messageId);
        if (!(await isMessageVisible(message))) {
          return errorResult(`Message '${messageId}' not found`);
        }

        const { opens } = messageTrackingSummary(message);
        if (!opens) {
          return errorResult(`Message '${messageId}' has no open-tracking data`);
        }

        return textResult({
          id: message.id,
          threadId: message.threadId,
          subject: message.subject,
          date: message.date,
          accountId: message.accountId,
          opens,
        });
      },
    },
  ],
  [
    'list_tracked_messages',
    {
      description:
        'List previously tracked sent messages and their locally stored historical read receipts. New messages are not tracked. Use sentAfter/sentBefore to bound by send date and openedAfter to filter by when a recorded open happened.',
      schema: {
        accountId: z.string().optional().describe('Restrict to a single account'),
        sentAfter: z.string().optional().describe('ISO 8601 date - only messages sent after this'),
        sentBefore: z
          .string()
          .optional()
          .describe('ISO 8601 date - only messages sent before this'),
        openedAfter: z
          .string()
          .optional()
          .describe(
            'ISO 8601 date - only include messages with an open event at/after this time (filters on activity time, not send date)'
          ),
        minOpens: z
          .number()
          .optional()
          .describe('Only include messages with at least this many total opens'),
        limit: z.number().optional().default(50).describe('Max results to return (default 50)'),
        offset: z.number().optional().default(0).describe('Offset for pagination'),
      },
      handler: async ({
        accountId,
        sentAfter,
        sentBefore,
        openedAfter,
        minOpens,
        limit,
        offset,
      }) => {
        if (accountId) {
          const err = checkAccountAccess(accountId);
          if (err) return errorResult(err);
        }

        const sentAfterDate = sentAfter ? new Date(sentAfter) : undefined;
        if (sentAfterDate && isNaN(sentAfterDate.getTime())) {
          return errorResult(`Invalid sentAfter date: '${sentAfter}'`);
        }
        const sentBeforeDate = sentBefore ? new Date(sentBefore) : undefined;
        if (sentBeforeDate && isNaN(sentBeforeDate.getTime())) {
          return errorResult(`Invalid sentBefore date: '${sentBefore}'`);
        }
        const openedAfterTs = openedAfter ? new Date(openedAfter).getTime() / 1000 : undefined;
        if (openedAfterTs !== undefined && isNaN(openedAfterTs)) {
          return errorResult(`Invalid openedAfter date: '${openedAfter}'`);
        }

        let dbQuery = DatabaseStore.findAll<Message>(Message)
          .where([Message.attributes.draft.equal(false)])
          .where(Message.attributes.pluginMetadata.contains(OPEN_TRACKING_ID))
          .distinct()
          .order(Message.attributes.date.descending());

        if (accountId) {
          dbQuery = dbQuery.where({ accountId });
        } else {
          const allowedIds = getAllowedAccountIds(AccountStore.accounts().map((a) => a.id));
          dbQuery = dbQuery.where(Message.attributes.accountId.in(allowedIds));
        }
        if (sentAfterDate)
          dbQuery = dbQuery.where(Message.attributes.date.greaterThan(sentAfterDate));
        if (sentBeforeDate)
          dbQuery = dbQuery.where(Message.attributes.date.lessThan(sentBeforeDate));

        const messages = await dbQuery;

        // Metadata contents (open timestamps) aren't queryable in SQL,
        // so activity-based filters — and folder-level access filtering — are
        // applied in-memory after the bounded fetch above.
        let candidates = (await allowedMessages(messages)).map((m) => ({
          message: m,
          tracking: messageTrackingSummary(m),
        }));

        candidates = candidates.filter(({ tracking }) => {
          if (minOpens !== undefined && (!tracking.opens || tracking.opens.count < minOpens)) {
            return false;
          }
          if (openedAfterTs !== undefined) {
            const hasRecentOpen =
              !!tracking.opens && tracking.opens.events.some((e) => e.timestamp >= openedAfterTs);
            if (!hasRecentOpen) return false;
          }
          return true;
        });

        const total = candidates.length;
        const page = candidates.slice(offset || 0, (offset || 0) + (limit || 50));

        const results = page.map(({ message, tracking }) => ({
          id: message.id,
          threadId: message.threadId,
          subject: message.subject,
          to: (message.to || []).map((c) => ({ name: c.name, email: c.email })),
          date: message.date,
          accountId: message.accountId,
          opens: tracking.opens,
        }));

        return textResult({ total, messages: results });
      },
    },
  ],
]);

/** Historical reads stay local; link tracking is unavailable in this fork. */
export function localToolOverride(name: string): LocalToolOverride | false | undefined {
  if (name === 'get_top_links') return false;
  return historicalTools.get(name);
}
