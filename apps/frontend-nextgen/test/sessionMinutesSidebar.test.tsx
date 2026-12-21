/** @jest-environment jsdom */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { SessionMinutesSidebar } from '../src/pages/Workspace/components/GroupChatPane/SessionMinutesSidebar';
import { joinBriefPolicy, sessionMinutes } from '../src/services/workspace/sessionMinutesService';

jest.mock('../src/services/workspace/sessionMinutesService', () => ({
  sessionMinutes: jest.fn(), joinBriefPolicy: jest.fn(), minutesSources: jest.fn(),
}));

const props = { actor: 'reader', sessionId: 'meeting', participants: [], onClose: jest.fn(), onLocate: jest.fn() };
const initial = { status: 'not_started', document_id: '', revision: 0, limited_coverage: true, blocks: [] };
const api = sessionMinutes as jest.Mock;

beforeEach(() => { jest.resetAllMocks(); });

test('opening the reader neither starts the model nor probes manager settings; coverage stays visible after start', async () => {
  api.mockResolvedValueOnce(initial).mockResolvedValue({ ...initial, status: 'pending', document_id: 'view' });
  (joinBriefPolicy as jest.Mock).mockResolvedValue(false);
  render(<SessionMinutesSidebar {...props} />);
  await screen.findByText('尚未开启');
  expect(api).toHaveBeenCalledTimes(1);
  expect(joinBriefPolicy).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '开启 30 分钟' }));
  await screen.findByText('正在生成首段纪要…');
  expect(screen.getByText(/覆盖受限/)).toBeTruthy();
  expect(api.mock.calls[1][1]).toBe('start');
  fireEvent.click(screen.getByRole('button', { name: '入群摘要' }));
  await screen.findByRole('switch', { name: '新 Bot 入群摘要' });
  expect(joinBriefPolicy).toHaveBeenCalledWith('meeting');
  expect(screen.queryByLabelText('Bot入群摘要调试')).toBeNull();
  fireEvent.click(screen.getByLabelText('关闭纪要'));
  expect(props.onClose).toHaveBeenCalledTimes(1);
});

test('one tail boundary, no empty-success message during retry, and no old document after a denied poll', async () => {
  jest.useFakeTimers();
  try {
    api.mockResolvedValueOnce({ ...initial, status: 'retrying', document_id: 'view', blocks: [
      { fixed: true, markdown: '原报价 900 元' }, { fixed: false, markdown: '暂不订场' },
      { fixed: false, markdown: '周三核对' },
    ] }).mockRejectedValueOnce(new Error('读取被拒绝'));
    await act(async () => { render(<SessionMinutesSidebar {...props} />); });
    expect(screen.getByText(/后台正在重试/)).toBeTruthy();
    expect(screen.getAllByText(/以下内容可能随讨论更新/)).toHaveLength(1);
    expect(screen.getByText('原报价 900 元')).toBeTruthy();
    await act(async () => { jest.advanceTimersByTime(3000); });
    expect(screen.queryByRole('article')).toBeNull();
    expect(screen.getByRole('alert').textContent).toBe('读取被拒绝');
  } finally {
    jest.useRealTimers();
  }
});

test.each([
  ['complete', '这次会话没有生成纪要正文。'], ['observing', '暂时没有需要记录的内容。新讨论会自动更新到这里。'],
  ['paused', '尚未生成正文，续期后将继续整理。'], ['blocked', '尚未生成正文。请先检查输入大小。'],
  ['expired', '旧视角的纪要已隐藏，请重新开启。'],
])('empty state explains %s', async (status, hint) => {
  api.mockResolvedValue({ ...initial, status });
  render(<SessionMinutesSidebar {...props} />);
  await screen.findByText(hint);
  expect(screen.queryByRole('article')).toBeNull();
  expect(!!screen.queryByRole('button', { name: /30 分钟/ })).toBe(status !== 'complete');
});

test('a finished session with fallback blocks does not claim a fully generated summary', async () => {
  api.mockResolvedValue({ ...initial, status: 'complete', document_id: 'view', blocks: [
    { fixed: true, recovery: 'source', markdown: '未整理' },
    { fixed: true, recovery: 'evidence', markdown: '**待核对**：预算暂定' },
    { fixed: true, markdown: '周五前完成预订。' },
  ] });
  render(<SessionMinutesSidebar {...props} />);
  await screen.findByText('已记录至会话结束');
  expect(screen.getByText(/有 2 处未能自动整理/)).toBeTruthy();
  expect(screen.getByText(/覆盖受限/)).toBeTruthy();
  expect(screen.queryByText('纪要已完成')).toBeNull();
  expect(screen.getByText('周五前完成预订。')).toBeTruthy();
});
