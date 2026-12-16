import { useState } from 'react';
import { Button, Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui';
import { Spin } from '@/components/ui/Spin';
import type { ParticipantView } from '@/domain/collaboration';
import { useBotBriefDebug } from '@/pages/Workspace/hooks/useBotBriefDebug';
import { MinutesMarkdown } from './MinutesMarkdown';

function BotBriefPreview({ sessionId, botId }: { sessionId: string; botId: string }) {
  const view = useBotBriefDebug(sessionId, botId);
  const messages = view.messages.filter((m) => m.message_type !== 'system' && m.content.trim());
  const oldest = view.messages.reduce<number | undefined>((value, m) => value === undefined ? m.timestamp : Math.min(value, m.timestamp), undefined);
  return <div className="space-y-3">
    <div className="flex gap-2">
      <Button variant="outline" size="sm" disabled={view.loading || view.generating} onClick={() => void view.refresh()}>刷新最近消息</Button>
      <Button variant="ghost" size="sm" disabled={view.loading || view.generating || view.messages.length < 100 || oldest === undefined}
        onClick={() => void view.refresh(String(oldest))}>更早消息</Button>
    </div>
    {view.loading ? <Spin /> : <Select value={view.selected} onValueChange={view.select}>
      <SelectTrigger aria-label="摘要截止消息"><SelectValue placeholder="选择消息作为加入时点" /></SelectTrigger>
      <SelectContent>{messages.map((m) => <SelectItem key={m.id} value={m.id}>
        {new Date(m.timestamp).toLocaleTimeString()} · {m.bot_name || m.sender}：{m.content.slice(0, 100)}
      </SelectItem>)}</SelectContent>
    </Select>}
    <p className="text-xs text-muted-foreground">每页最多100条。仅持久化业务消息可用；工具或编排记录若不可用于摘要，服务端会明确拒绝。</p>
    <Button variant="outline" disabled={!view.selected || view.generating || view.loading} onClick={() => void view.generate()}>
      {view.generating ? <Spin className="py-0" /> : null}{view.data?.status === 'blocked' ? '重试该时点摘要' : '生成 / 查看该时点摘要'}
    </Button>
    {view.error ? <p role="alert" className="text-sm text-destructive">{view.error}</p> : null}
    {view.data ? <div aria-live="polite" className="space-y-2">
      <p className="text-xs text-muted-foreground">截止消息 #{view.data.cutoff_seq} · {view.data.status === 'ready' ? `已就绪 · Evidence ${view.data.evidence_count} 条` :
        view.data.status === 'blocked' ? '生成已暂停' :
          view.data.status === 'retrying' ? '暂时失败，将自动重试' : '生成中（并非没有历史）'}</p>
      {view.data.status === 'ready' ? <section aria-label="给Bot的上文摘要"><MinutesMarkdown text={view.data.markdown} /></section> : null}
    </div> : null}
  </div>;
}

export function BotBriefDebug({ sessionId, participants }: { sessionId: string; participants: ParticipantView[] }) {
  const bots = participants.filter((p) => p.kind === 'bot');
  const [botId, setBotId] = useState(bots[0]?.actorId ?? '');
  return <section aria-label="Bot入群摘要调试" className="space-y-3 border-t border-border pt-3">
    <h4 className="text-sm font-medium">调试：在某条消息后加入</h4>
    <p className="text-xs text-muted-foreground">选择一个Bot及消息，预览截至该消息（含）的上文摘要。仅按此Bot当前获准的历史生成，不模拟权限变更、不实际入群，也不发送消息。仅能选择你有权查看的Bot。</p>
    <Select value={botId} onValueChange={setBotId}>
      <SelectTrigger aria-label="摘要Bot视角"><SelectValue placeholder="选择Bot" /></SelectTrigger>
      <SelectContent>{bots.map((p) => <SelectItem key={p.actorId} value={p.actorId}>{p.name}</SelectItem>)}</SelectContent>
    </Select>
    {botId ? <BotBriefPreview key={`${sessionId}:${botId}`} sessionId={sessionId} botId={botId} /> :
      <p className="text-xs text-muted-foreground">当前会话没有可选择的Bot。</p>}
  </section>;
}
