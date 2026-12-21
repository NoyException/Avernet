import { joinBriefPolicy, minutesSources, sessionMinutes } from '@/services/workspace/sessionMinutesService';
import { backendRequest } from '@/services/backendApi/httpClient';

jest.mock('@/services/backendApi/httpClient', () => ({ backendRequest: jest.fn() }));
const api = backendRequest as jest.Mock;
const view = { sessionId: 'a/b', actor: 'human_a' };
const signal = new AbortController().signal;
const path = '/openapi/v1/collaboration/sessions/a%2Fb/minutes';
const doc = {
  document_id: 'doc', revision: 7, status: 'observing', limited_coverage: true,
  blocks: [{ markdown: '价格', fixed: false }],
};

beforeEach(() => api.mockReset());

test('read and start return only the document and send only the selected view', async () => {
  api.mockResolvedValue({ code: 20000, data: doc });
  for (const action of ['read', 'start'] as const) {
    await expect(sessionMinutes(view, action, signal)).resolves.toEqual(doc);
    expect(api).toHaveBeenLastCalledWith(path, {
      method: action === 'read' ? 'GET' : 'POST', signal, params: { view_bot_id: view.actor },
      injectUserId: false, suppressErrorNotification: true,
    });
  }
});

test.each([
  { code: 40300, data: doc }, { code: 20000 }, { code: 20000, data: { ...doc, status: 'expired' } },
  { code: 20000, data: { ...doc, status: 'complete' } },
  { code: 20000, data: { ...doc, revision: -1 } }, { code: 20000, data: { ...doc, blocks: null } },
  { code: 20000, data: { ...doc, blocks: [...doc.blocks, { fixed: true, markdown: '错序' }] } },
])('denied envelopes and malformed projections fail closed %#', async response => {
  api.mockResolvedValue(response);
  await expect(sessionMinutes(view, 'read', signal)).rejects.toThrow();
});

test('citation lookups never send the document body and require hydrated originals', async () => {
  const query = { ...view, ...doc, block: 0 };
  const row = { event_id: 'a', text: '原话', speaker: '甲', seq: 1, occurred_at: 9, activity: null, context: false };
  api.mockResolvedValueOnce({ code: 20000, data: [row] });
  await expect(minutesSources(query, signal)).resolves.toEqual([row]);
  expect(api).toHaveBeenCalledWith(`${path}/sources`, expect.objectContaining({
    params: { view_bot_id: view.actor, document_id: 'doc', revision: 7, block: 0 }, signal,
  }));
  const malformed = { run_id: 'run', event: 'output', loop_path: {} };
  for (const data of [[], [{ ...row, text: undefined }], [{ ...row, activity: malformed }]]) {
    api.mockResolvedValueOnce({ code: 20000, data });
    await expect(minutesSources(query, signal)).rejects.toThrow();
  }
});

test('false is a valid policy value, not a read; reject a non-boolean acknowledgement', async () => {
  api.mockResolvedValueOnce({ code: 20000, data: { enabled: false } });
  await expect(joinBriefPolicy(view.sessionId, false)).resolves.toBe(false);
  expect(api).toHaveBeenCalledWith(`${path}/join-brief`, expect.objectContaining({
    method: 'POST', data: { enabled: false }, injectUserId: false,
  }));
  api.mockResolvedValueOnce({ code: 20000, data: { enabled: 'false' } });
  await expect(joinBriefPolicy(view.sessionId)).rejects.toThrow();
});

test('recovery metadata is optional, typed and restricted to the frozen prefix', async () => {
  for (const recovery of ['source', 'evidence']) {
    const data = { ...doc, blocks: [{ fixed: true, markdown: '待核对', recovery }, ...doc.blocks] };
    api.mockResolvedValueOnce({ code: 20000, data });
    await expect(sessionMinutes(view, 'read', signal)).resolves.toEqual(data);
  }
  for (const [fixed, recovery] of [[false, 'source'], [true, 'unknown'], [true, null]]) {
    api.mockResolvedValueOnce({ code: 20000, data: { ...doc, blocks: [{ fixed, markdown: '待核对', recovery }] } });
    await expect(sessionMinutes(view, 'read', signal)).rejects.toThrow();
  }
});
