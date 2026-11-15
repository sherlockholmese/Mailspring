import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js';
import { Actions, DatabaseStore, Message } from 'mailspring-exports';
import { registerTools, clearAuditLog } from '../lib/mcp-tools';

describe('Local MCP tool registration', function () {
  beforeEach(function () {
    this.server = new McpServer({ name: 'local-mcp-spec', version: '0.0.1' });
    this.client = new Client({ name: 'local-mcp-spec', version: '0.0.1' });
    spyOn(Actions, 'queueTask');
    spyOn(DatabaseStore, 'find');
    spyOn(DatabaseStore, 'findAll');
    registerTools(this.server);
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    waitsForPromise(() =>
      Promise.all([this.server.connect(serverTransport), this.client.connect(clientTransport)])
    );
  });

  afterEach(function () {
    clearAuditLog();
    waitsForPromise(() => this.client.close());
  });

  it('omits link analytics and exposes only historical open-receipt schemas', function () {
    waitsForPromise(async () => {
      const { tools } = await this.client.listTools();
      expect(tools.some((t) => t.name === 'get_top_links')).toBe(false);
      const tracked = tools.find((t) => t.name === 'list_tracked_messages');
      expect(tracked.description).toContain('New messages are not tracked');
      expect(tracked.inputSchema.properties.trackingType).toBe(undefined);
      expect(tracked.inputSchema.properties.minClicks).toBe(undefined);
      expect(tools.some((t) => t.name === 'create_draft')).toBe(true);
      expect(DatabaseStore.find).not.toHaveBeenCalled();
      expect(DatabaseStore.findAll).not.toHaveBeenCalled();
      expect(Actions.queueTask).not.toHaveBeenCalled();
    });
  });

  it('cannot invoke the retained upstream link-analytics handler', function () {
    waitsForPromise(async () => {
      const result: any = await this.client.callTool({ name: 'get_top_links', arguments: {} });
      expect(result.isError).toBe(true);
      expect(DatabaseStore.findAll).not.toHaveBeenCalled();
    });
  });

  it('reads historical opens without exposing link-tracking metadata or queuing work', function () {
    const message = new Message({ id: 'old-message', accountId: TEST_ACCOUNT_ID });
    spyOn(message, 'metadataForPluginId').andCallFake((id) =>
      id === 'open-tracking'
        ? { open_count: 2, open_data: [{ recipient: 'a@example.com', timestamp: 1 }] }
        : { links: [{ url: 'https://example.com', click_count: 50 }] }
    );
    (DatabaseStore.find as jasmine.Spy).andReturn(Promise.resolve(message));

    waitsForPromise(async () => {
      const result: any = await this.client.callTool({
        name: 'get_message_tracking',
        arguments: { messageId: message.id },
      });
      expect(result.isError).toBeFalsy();
      const data = JSON.parse(result.content[0].text);
      expect(data.opens.count).toBe(2);
      expect(data.links).toBe(undefined);
      expect(message.metadataForPluginId).not.toHaveBeenCalledWith('link-tracking');
      expect(Actions.queueTask).not.toHaveBeenCalled();
    });
  });

  it('keeps account authorization on overridden tools', function () {
    AppEnv.config.set('core.mcp.enabledAccounts', { [TEST_ACCOUNT_ID]: { enabled: true } });
    waitsForPromise(async () => {
      const result: any = await this.client.callTool({
        name: 'list_tracked_messages',
        arguments: { accountId: 'not-an-allowed-account' },
      });
      expect(result.isError).toBe(true);
      expect(JSON.parse(result.content[0].text).error).toContain('not enabled for MCP access');
      expect(DatabaseStore.findAll).not.toHaveBeenCalled();
    });
  });

  it('withholds historical receipts from an excluded folder', function () {
    AppEnv.config.set('core.mcp.enabledAccounts', {
      [TEST_ACCOUNT_ID]: { enabled: true, excludedFolderIds: ['private-folder'] },
    });
    const message = new Message({
      id: 'private-message',
      accountId: TEST_ACCOUNT_ID,
      folders: { 'private-folder': 0 },
    });
    spyOn(message, 'metadataForPluginId');
    (DatabaseStore.find as jasmine.Spy).andReturn(Promise.resolve(message));

    waitsForPromise(async () => {
      const result: any = await this.client.callTool({
        name: 'get_message_tracking',
        arguments: { messageId: message.id },
      });
      expect(result.isError).toBe(true);
      expect(message.metadataForPluginId).not.toHaveBeenCalled();
      expect(Actions.queueTask).not.toHaveBeenCalled();
    });
  });
});
