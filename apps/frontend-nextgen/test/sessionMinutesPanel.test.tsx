/** @jest-environment jsdom */
import { act, renderHook, waitFor } from '@testing-library/react';
import { useSessionMinutes } from '../src/pages/Workspace/hooks/useSessionMinutes';
import { sessionMinutes } from '../src/services/workspace/sessionMinutesService';

jest.mock('../src/services/workspace/sessionMinutesService', () => ({ sessionMinutes: jest.fn() }));
const api = sessionMinutes as jest.Mock;
const view = { sessionId: 'session', actor: 'human_1' };
const data = (text: string) => ({
  document_id: 'view', revision: 1, blocks: [{ markdown: text, fixed: false }],
  limited_coverage: false, status: 'observing',
});

beforeEach(() => api.mockReset());

test('reads do not start generation and explicit enable uses POST semantics', async () => {
  api.mockResolvedValue(data('当前纪要'));
  const { result } = renderHook(() => useSessionMinutes('session', 'human_1'));
  await waitFor(() => expect(result.current.data?.blocks[0]?.markdown).toBe('当前纪要'));
  expect(api).toHaveBeenCalledWith(view, 'read', expect.any(AbortSignal));
  await act(async () => { await result.current.start(); });
  expect(api).toHaveBeenCalledWith(view, 'start', expect.any(AbortSignal));
});

test('identity switch clears previous private Markdown and ignores its late response', async () => {
  let resolveOld: (value: unknown) => void = () => undefined;
  api.mockReturnValueOnce(new Promise(resolve => { resolveOld = resolve; })).mockResolvedValue(data('新身份纪要'));
  const { result, rerender } = renderHook(({ actor }) => useSessionMinutes('session', actor), {
    initialProps: { actor: 'human_old' },
  });
  rerender({ actor: 'human_new' });
  expect(api.mock.calls[0][2].aborted).toBe(true);
  await waitFor(() => expect(result.current.data?.blocks[0]?.markdown).toBe('新身份纪要'));
  await act(async () => resolveOld(data('旧身份秘密')));
  expect(result.current.data?.blocks[0]?.markdown).toBe('新身份纪要');
});

test('authorization failure hides old Markdown', async () => {
  api.mockResolvedValueOnce(data('仅旧授权可见')).mockRejectedValueOnce(new Error('forbidden'));
  const { result } = renderHook(() => useSessionMinutes('session', 'human_1'));
  await waitFor(() => expect(result.current.data).toBeDefined());
  await act(async () => { await result.current.start(); });
  expect(result.current.data).toBeUndefined();
  expect(result.current.error).toBe('forbidden');
});

test('a start click supersedes an unfinished read without sending duplicate POSTs', async () => {
  let finishRead: (value: unknown) => void = () => undefined;
  const read = new Promise(resolve => { finishRead = resolve; });
  api.mockReturnValueOnce(read).mockResolvedValueOnce(data('已开启'));
  const { result } = renderHook(() => useSessionMinutes('session', 'human_1'));
  await act(async () => { await Promise.all([result.current.start(), result.current.start()]); });
  expect(api).toHaveBeenCalledTimes(2);
  expect(api.mock.calls[0][2].aborted).toBe(true);
  expect(api).toHaveBeenLastCalledWith(view, 'start', expect.any(AbortSignal));
  await act(async () => { finishRead(data('尚未开启')); await read; });
  expect(result.current.data?.blocks[0]?.markdown).toBe('已开启');
  expect(result.current.starting).toBe(false);
});

test('a rejected citation clears the view without racing an in-flight renewal', async () => {
  let finish: (value: unknown) => void = () => undefined;
  let recheck: (value: unknown) => void = () => undefined;
  api.mockResolvedValueOnce(data('旧稿'))
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
    .mockReturnValueOnce(new Promise(resolve => { recheck = resolve; }));
  const { result } = renderHook(() => useSessionMinutes('session', 'human_1'));
  await waitFor(() => expect(result.current.data).toBeDefined());
  act(() => { void result.current.start(); result.current.invalidate(); });
  expect(result.current.data).toBeUndefined();
  expect(result.current.starting).toBe(true);
  expect(api).toHaveBeenCalledTimes(2);
  await act(async () => finish(data('续期时的旧稿')));
  expect(api).toHaveBeenLastCalledWith(view, 'read', expect.any(AbortSignal));
  expect(result.current.data).toBeUndefined();
  await act(async () => recheck(data('新稿')));
  expect(result.current.data?.blocks[0]?.markdown).toBe('新稿');
});
