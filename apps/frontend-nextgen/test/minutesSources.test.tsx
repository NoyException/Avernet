/** @jest-environment jsdom */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { JoinBriefSetting, MinutesBlocks } from '../src/pages/Workspace/components/GroupChatPane/MinutesBlocks';
import { joinBriefPolicy, minutesSources } from '../src/services/workspace/sessionMinutesService';

jest.mock('../src/services/workspace/sessionMinutesService', () => ({
  minutesSources: jest.fn(), joinBriefPolicy: jest.fn(),
}));

const sources = minutesSources as jest.Mock;
const policy = joinBriefPolicy as jest.Mock;
const data = {
  document_id: 'view', revision: 7, status: 'observing', limited_coverage: false, evidence_count: 2,
  observed_through_seq: 44, extracted_through_seq: 44, rendered_through_seq: 44,
  fixed_markdown: '甲判断库存足够', editable_markdown: '甲撤回判断',
  blocks: [{ markdown: '甲判断库存足够', fixed: true }, { markdown: '甲撤回判断', fixed: false }],
};
const props = { data, actor: 'human_a', sessionId: 's', onLocate: jest.fn(), invalidate: jest.fn() };
const row = { text: '我撤回之前的判断', event_id: 'm44', seq: 44, speaker: '甲', occurred_at: 123, context: false };

beforeEach(() => { jest.resetAllMocks(); });

test('frozen and tail citations bind view and revision and navigate by canonical ID', async () => {
  sources.mockResolvedValue({ data: [row] });
  render(<MinutesBlocks {...props} />);
  const links = screen.getAllByText('查看来源');
  fireEvent.click(links[0]);
  expect(sources).toHaveBeenCalledWith('s', 'human_a', 'view', 7, 0, expect.anything());
  fireEvent.click(await screen.findByRole('button', { name: /#44/ }));
  expect(screen.getByText('我撤回之前的判断')).toBeTruthy();
  expect(props.onLocate).toHaveBeenCalledWith('m44');
  fireEvent.click(links[1]);
  await waitFor(() => expect(sources).toHaveBeenLastCalledWith('s', 'human_a', 'view', 7, 1, expect.anything()));
});

test('a superseded citation request cannot replace newer rows or restore a previous view', async () => {
  let resolve: (value: unknown) => void = () => undefined;
  sources.mockReturnValueOnce(new Promise(done => { resolve = done; })).mockResolvedValue({ data: [row] });
  const { rerender } = render(<MinutesBlocks {...props} key="original" />);
  const buttons = screen.getAllByText('查看来源');
  fireEvent.click(buttons[0]);
  fireEvent.click(buttons[1]);
  await screen.findByRole('button', { name: /#44/ });
  await act(async () => resolve({ data: [{ ...row, speaker: '不可见' }] }));
  expect(screen.queryByText('不可见')).toBeNull();
  rerender(<MinutesBlocks {...props} key="new" actor="human_b" />);
  expect(screen.queryByRole('button', { name: /#44/ })).toBeNull();
});

test('a rejected reference invalidates the document', async () => {
  sources.mockRejectedValue(new Error('expired'));
  render(<MinutesBlocks {...props} />);
  fireEvent.click(screen.getAllByText('查看来源')[0]);
  await waitFor(() => expect(props.invalidate).toHaveBeenCalledTimes(1));
});

test('join summaries are independent and the switch only reflects the server response', async () => {
  policy.mockResolvedValueOnce({ data: { enabled: false } }).mockResolvedValueOnce({ data: { enabled: true } });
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
  sources.mockResolvedValue({ data: [{ ...row, speaker_name: '甲同学',
    activity: { event: 'output', run_id: 'run', node: null } }] });
  render(<MinutesBlocks {...props} />);
  fireEvent.click(screen.getAllByText('查看来源')[0]);
  const original = await screen.findByText(row.text);
  expect(original.textContent).toBe(row.text);
  expect(screen.getByText(/节点产出/)).not.toBe(original);
  expect(screen.getByTitle(row.speaker).textContent).toBe('甲同学');
});
