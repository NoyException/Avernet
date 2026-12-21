/** @jest-environment jsdom */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { JoinBriefSetting } from '../src/pages/Workspace/components/GroupChatPane/MinutesBotSettings';
import { MinutesBlocks } from '../src/pages/Workspace/components/GroupChatPane/MinutesBlocks';
import { joinBriefPolicy, minutesSources } from '../src/services/workspace/sessionMinutesService';

jest.mock('../src/services/workspace/sessionMinutesService', () => ({
  minutesSources: jest.fn(), joinBriefPolicy: jest.fn(),
}));

const sources = minutesSources as jest.Mock;
const policy = joinBriefPolicy as jest.Mock;
const data = {
  document_id: 'view', revision: 7, status: 'observing' as const, limited_coverage: false,
  blocks: [{ markdown: '甲判断库存足够', fixed: true }, { markdown: '甲撤回判断', fixed: false }],
};
const props = { data, actor: 'human_a', sessionId: 's', onLocate: jest.fn(), invalidate: jest.fn() };
const row = { text: '我撤回之前的判断', event_id: 'm44', seq: 44, speaker: '甲', occurred_at: 123, context: false };

beforeEach(() => { jest.resetAllMocks(); });

test('frozen and tail citations bind view and revision and navigate by canonical ID', async () => {
  sources.mockResolvedValue([row]);
  render(<MinutesBlocks {...props} />);
  const links = screen.getAllByRole('button', { name: /查看来源/ });
  fireEvent.click(links[0]);
  expect(sources).toHaveBeenCalledWith({ sessionId: 's', actor: 'human_a', document_id: 'view', revision: 7, block: 0 }, expect.any(AbortSignal));
  fireEvent.click(await screen.findByRole('button', { name: /#44/ }));
  expect(screen.getByText('我撤回之前的判断')).toBeTruthy();
  expect(props.onLocate).toHaveBeenCalledWith('m44');
  fireEvent.click(links[1]);
  await waitFor(() => expect(sources).toHaveBeenLastCalledWith(expect.objectContaining({ block: 1 }), expect.any(AbortSignal)));
});

test('a superseded citation request cannot replace newer rows or restore a previous view', async () => {
  let resolve: (value: unknown) => void = () => undefined;
  sources.mockReturnValueOnce(new Promise(done => { resolve = done; })).mockResolvedValue([row]);
  const { rerender } = render(<MinutesBlocks {...props} />);
  const buttons = screen.getAllByRole('button', { name: /查看来源/ });
  fireEvent.click(buttons[0]);
  fireEvent.click(buttons[1]);
  await screen.findByRole('button', { name: /#44/ });
  await act(async () => resolve([{ ...row, speaker: '不可见' }]));
  expect(screen.queryByText('不可见')).toBeNull();
  rerender(<MinutesBlocks {...props} actor="human_b" />);
  expect(screen.queryByRole('button', { name: /#44/ })).toBeNull();
});

test('a rejected reference invalidates the document', async () => {
  sources.mockRejectedValue(new Error('expired'));
  render(<MinutesBlocks {...props} />);
  fireEvent.click(screen.getAllByRole('button', { name: /查看来源/ })[0]);
  await waitFor(() => expect(props.invalidate).toHaveBeenCalledTimes(1));
});

test('join summaries are independent and the switch only reflects the server response', async () => {
  policy.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
  render(<JoinBriefSetting sessionId="s" />);
  const toggle = await screen.findByRole('switch');
  expect(toggle.getAttribute('aria-checked')).toEqual('false');
  expect(policy).toHaveBeenCalledWith('s');
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle.getAttribute('aria-checked')).toEqual('true'));
  expect(policy).toHaveBeenLastCalledWith('s', true);
});

test('non-managers have no switch', async () => {
  policy.mockRejectedValue(new Error('forbidden'));
  await act(async () => { render(<JoinBriefSetting sessionId="s" />); });
  expect(screen.queryByRole('switch')).toBeNull();
});

test('activity is labeled separately from verbatim source text, including nodes without an attempt', async () => {
  sources.mockResolvedValue([{ ...row, speaker_name: '甲同学',
    activity: { event: 'output', run_id: 'run', node: null, loop_path: [{ loop_id: '复核', iteration: 2, max_iterations: 3 }] } }]);
  render(<MinutesBlocks {...props} />);
  fireEvent.click(screen.getAllByRole('button', { name: /查看来源/ })[0]);
  const original = await screen.findByText(row.text);
  expect(original.textContent).toBe(row.text);
  expect(screen.getByText(/节点产出/)).not.toBe(original);
  expect(screen.getByText(/Run run/)).toBeTruthy();
  expect(screen.getByText(/复核（2\/3）/)).toBeTruthy();
  expect(screen.getByTitle(row.speaker).textContent).toBe('甲同学');
});

test('same-revision polls keep the open citation; a new revision resets only the source, not table scroll', async () => {
  const doc = { ...data, blocks: [{ fixed: true, markdown: '| 地点 | 报价 |\n|---|---|\n| 竹廊 | 650 |' }] };
  sources.mockResolvedValue([row]);
  const { rerender } = render(<MinutesBlocks {...props} data={doc} />);
  const scroller = screen.getByRole('table').parentElement!;
  scroller.scrollLeft = 37;
  fireEvent.click(screen.getByRole('button', { name: '查看来源 1' }));
  await screen.findByText(row.text);
  rerender(<MinutesBlocks {...props} data={{ ...doc }} />);
  expect(screen.getByText(row.text)).toBeTruthy();
  rerender(<MinutesBlocks {...props} data={{ ...doc, revision: 8 }} />);
  expect(screen.queryByText(row.text)).toBeNull();
  expect(screen.getByRole('table').parentElement).toBe(scroller);
  expect(scroller.scrollLeft).toBe(37);
  expect(sources).toHaveBeenCalledTimes(1);
});

test('a late rejection from an old revision cannot invalidate a newer document', async () => {
  let reject: () => void = () => undefined;
  sources.mockReturnValueOnce(new Promise((_, fail) => { reject = fail; }));
  const { rerender } = render(<MinutesBlocks {...props} />);
  fireEvent.click(screen.getByRole('button', { name: '查看来源 2' }));
  rerender(<MinutesBlocks {...props} data={{ ...data, revision: 8 }} />);
  await act(async () => reject());
  expect(sources.mock.calls[0][1].aborted).toBe(true);
  expect(props.invalidate).not.toHaveBeenCalled();
});

test('deferred originals are opt-in, literal text; recovery evidence cannot create links', async () => {
  const text = '![图](https://example.invalid) <script>bad()</script>\n# 不可信的标题';
  sources.mockResolvedValue([{ ...row, text }]);
  const doc = { ...data, blocks: [
    { fixed: true, recovery: 'source' as const, markdown: '占位提示' },
    { fixed: true, recovery: 'evidence' as const, markdown: '**待核对**：\\[链接\\]\\(https\\:\\/\\/example\\.invalid\\)' },
    ...data.blocks,
  ] };
  const { container } = render(<MinutesBlocks {...props} data={doc} />);
  expect(sources).not.toHaveBeenCalled();
  expect(container.textContent).not.toContain('不可信的标题');
  fireEvent.click(screen.getByRole('button', { name: /未整理的发言 · 查看原文/ }));
  await screen.findByText(/不可信的标题/);
  expect(sources).toHaveBeenCalledWith(expect.objectContaining({ block: 0 }), expect.any(AbortSignal));
  expect(container.querySelector('script,img,a,h1')).toBeNull();
  expect(container.querySelector('li p')?.textContent).toBe(text);
  fireEvent.click(screen.getByRole('button', { name: /未整理的发言 · 收起原文/ }));
  expect(container.textContent).not.toContain('不可信的标题');
});
