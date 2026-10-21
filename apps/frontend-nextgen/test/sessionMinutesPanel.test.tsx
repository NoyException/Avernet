/** @jest-environment jsdom */
import { act, renderHook, waitFor } from '@testing-library/react';
import { useSessionMinutes } from '../src/pages/Workspace/hooks/useSessionMinutes';
import { sessionMinutes } from '../src/services/workspace/sessionMinutesService';

jest.mock('../src/services/workspace/sessionMinutesService', () => ({sessionMinutes:jest.fn()}));
const api = sessionMinutes as jest.Mock;
const data = (text: string) => ({data:{revision:1,observed_through_seq:3,extracted_through_seq:3,
  rendered_through_seq:3,fixed_markdown:'',editable_markdown:text,evidence_count:2,status:'live'}});

beforeEach(() => api.mockReset());

test('reads do not start generation and explicit enable uses POST semantics', async () => {
  api.mockResolvedValue(data('当前纪要'));
  const {result,unmount} = renderHook(() => useSessionMinutes('session','human_1'));
  await waitFor(() => expect(result.current.data?.editable_markdown).toBe('当前纪要'));
  expect(api).toHaveBeenCalledWith('session','human_1',false);
  await act(async () => { await result.current.start(); });
  expect(api).toHaveBeenCalledWith('session','human_1',true);
  unmount();
});

test('identity switch clears previous private Markdown and ignores its late response', async () => {
  let resolveOld: (value: unknown) => void = () => undefined;
  api.mockImplementation((_session: string, actor: string) => actor==='human_old'
    ? new Promise(resolve => {resolveOld=resolve;}) : Promise.resolve(data('新身份纪要')));
  const {result,rerender,unmount}=renderHook(({actor})=>useSessionMinutes('session',actor),{initialProps:{actor:'human_old'}});
  rerender({actor:'human_new'});
  await waitFor(()=>expect(result.current.data?.editable_markdown).toBe('新身份纪要'));
  await act(async()=>resolveOld(data('旧身份秘密')));
  expect(result.current.data?.editable_markdown).toBe('新身份纪要');
  unmount();
});

test('authorization failure hides old Markdown', async () => {
  api.mockResolvedValueOnce(data('仅旧授权可见')).mockRejectedValueOnce(new Error('forbidden'));
  const {result,unmount}=renderHook(()=>useSessionMinutes('session','human_1'));
  await waitFor(()=>expect(result.current.data).toBeDefined());
  await act(async()=>{await result.current.start();});
  expect(result.current.data).toBeUndefined();
  expect(result.current.error).toBe('forbidden');
  unmount();
});
