/** @jest-environment jsdom */
import { act, renderHook, waitFor } from '@testing-library/react';
import { useBotBriefDebug } from '../src/pages/Workspace/hooks/useBotBriefDebug';
import { listSessionMessages, prepareBotBriefAfter, readBotBrief } from '../src/services/workspace/botBriefDebugService';

jest.mock('../src/services/workspace/botBriefDebugService', () => ({
  listSessionMessages: jest.fn(), prepareBotBriefAfter: jest.fn(), readBotBrief: jest.fn(),
}));
const list = listSessionMessages as jest.Mock;
const prepare = prepareBotBriefAfter as jest.Mock;
const read = readBotBrief as jest.Mock;
const response = (status = 'ready', bot = 'bot-a', cutoff = 7) => ({data: {
  bot_id: bot, cutoff_seq: cutoff, status, markdown: status === 'ready' ? '截至指定消息的摘要' : '', evidence_count: 2,
}});

beforeEach(() => {
  jest.useRealTimers(); list.mockReset(); prepare.mockReset(); read.mockReset();
  list.mockResolvedValue({data: [{id: 'm7', timestamp: 1000, content: '计划', sender: 'a', message_type: 'bot'}]});
});

test('explicit selection prepares exactly once and polls the returned fixed cutoff', async () => {
  prepare.mockResolvedValue(response('pending')); read.mockResolvedValue(response());
  const {result,unmount} = renderHook(() => useBotBriefDebug('s','bot-a'));
  await waitFor(() => expect(result.current.messages).toHaveLength(1));
  expect(prepare).not.toHaveBeenCalled();
  act(() => result.current.select('m7'));
  jest.useFakeTimers();
  let task: Promise<void>;
  act(() => { task=result.current.generate(); });
  await act(async () => { await Promise.resolve(); });
  expect(result.current.data?.status).toBe('pending');
  expect(result.current.data?.markdown).toBe('');
  await act(async () => { jest.advanceTimersByTime(3000); await task!; });
  expect(prepare).toHaveBeenCalledTimes(1);
  expect(prepare).toHaveBeenCalledWith('s','bot-a','m7',expect.any(AbortSignal));
  expect(read).toHaveBeenCalledWith('s','bot-a',7,expect.any(AbortSignal));
  expect(result.current.data?.status).toBe('ready'); unmount();
});

test('Bot switch clears private text and ignores a late response', async () => {
  let resolve: (v: unknown) => void = () => undefined;
  prepare.mockImplementation(() => new Promise(r => {resolve=r;}));
  const {result,rerender,unmount}=renderHook(({bot})=>useBotBriefDebug('s',bot),{initialProps:{bot:'bot-a'}});
  await waitFor(()=>expect(result.current.messages).toHaveLength(1));
  act(()=>result.current.select('m7'));
  act(()=>{void result.current.generate();});
  rerender({bot:'bot-b'});
  await act(async()=>resolve(response()));
  expect(result.current.data).toBeUndefined();
  expect(read).not.toHaveBeenCalled();unmount();
});

test('authorization failure clears a prior ready result', async () => {
  prepare.mockResolvedValueOnce(response()).mockRejectedValueOnce(new Error('forbidden'));
  const {result,unmount}=renderHook(()=>useBotBriefDebug('s','bot-a'));
  await waitFor(()=>expect(result.current.messages).toHaveLength(1));
  act(()=>result.current.select('m7'));
  await act(async()=>{await result.current.generate();});
  expect(result.current.data?.status).toBe('ready');
  await act(async()=>{await result.current.generate();});
  expect(result.current.data).toBeUndefined(); expect(result.current.error).toBe('forbidden'); unmount();
});

test('unstarted job is an error, not an empty ready history', async () => {
  prepare.mockResolvedValue(response('not_started'));
  const {result,unmount}=renderHook(()=>useBotBriefDebug('s','bot-a'));
  await waitFor(()=>expect(result.current.messages).toHaveLength(1));
  act(()=>result.current.select('m7'));
  await act(async()=>{await result.current.generate();});
  expect(result.current.data).toBeUndefined();expect(result.current.error).toContain('未正确启动');unmount();
});

test('choosing another message cancels pending polling and clears result', async () => {
  prepare.mockResolvedValue(response('pending'));
  const {result,unmount}=renderHook(()=>useBotBriefDebug('s','bot-a'));
  await waitFor(()=>expect(result.current.messages).toHaveLength(1));
  act(()=>result.current.select('m7'));jest.useFakeTimers();
  let task: Promise<void>;
  act(()=>{task=result.current.generate();});
  await act(async()=>{await Promise.resolve();});
  expect(result.current.data?.status).toBe('pending');
  await act(async()=>{result.current.select('m8');await task!;jest.advanceTimersByTime(10000);});
  expect(result.current.data).toBeUndefined();expect(read).not.toHaveBeenCalled();unmount();
});

test('retries poll the fixed snapshot and blocked resumes only on explicit prepare', async () => {
  prepare.mockResolvedValueOnce(response('retrying')).mockResolvedValueOnce(response());
  read.mockResolvedValueOnce(response('blocked'));
  const { result, unmount } = renderHook(() => useBotBriefDebug('s', 'bot-a'));
  await waitFor(() => expect(result.current.messages).toHaveLength(1));
  act(() => result.current.select('m7'));
  jest.useFakeTimers();
  let pending: Promise<void>;
  await act(async () => { pending = result.current.generate(); await Promise.resolve(); });
  expect(result.current.data?.status).toBe('retrying');
  await act(async () => { jest.advanceTimersByTime(3000); await pending; });
  expect(result.current.error).toContain('容量');
  expect(result.current.data?.status).toBe('blocked');
  expect(result.current.generating).toBe(false);
  expect(prepare).toHaveBeenCalledTimes(1);
  await act(async () => { await result.current.generate(); });
  expect(prepare).toHaveBeenLastCalledWith('s', 'bot-a', 'm7', expect.any(AbortSignal));
  expect(result.current.data?.status).toBe('ready');
  unmount();
  jest.useRealTimers();
});
