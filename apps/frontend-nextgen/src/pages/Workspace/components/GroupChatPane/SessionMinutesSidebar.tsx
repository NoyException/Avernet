import { Button, IconButton } from '@/components/ui';
import { Spin } from '@/components/ui/Spin';
import { WORKSPACE_RIGHT_PANEL_LAYOUT } from '@/components/Workspace/workspacePanelLayout';
import type { ParticipantView } from '@/domain/collaboration';
import { useSessionMinutes } from '@/pages/Workspace/hooks/useSessionMinutes';
import type { SessionMinutesData } from '@/services/workspace/sessionMinutesService';
import { cn } from '@/utils/cn';
import { Bot, ChevronDown, FileText, ShieldAlert, X } from 'lucide-react';
import { useMemo, useState } from 'react';
import { ResizableWorkspaceSidebar } from '../ResizableWorkspaceSidebar';
import { MinutesBlocks } from './MinutesBlocks';
import { MinutesBotSettings } from './MinutesBotSettings';

const statusText: Record<SessionMinutesData['status'], string> = {
  not_started: '尚未开启',
  pending: '正在整理可见的讨论',
  observing: '已追上当前讨论',
  paused: '已暂停，续期后继续',
  complete: '纪要已完成',
  retrying: '生成失败，后台正在重试',
  blocked: '输入超出容量，需处理后重开',
  expired: '授权已变化',
};

function EmptyMinutes({ status }: Pick<SessionMinutesData, 'status'>) {
  if (status === 'pending') return <Spin tip="正在生成首段纪要…" />;
  const hint = {
    not_started: '开启后将整理可见的历史消息，并在接下来 30 分钟内跟进讨论。关闭面板不会停止记录。',
    observing: '暂时没有需要记录的内容。新讨论会自动更新到这里。',
    complete: '这次会话没有生成纪要正文。',
    paused: '尚未生成正文，续期后将继续整理。',
    expired: '旧视角的纪要已隐藏，请重新开启。',
    retrying: '尚未生成正文，重试成功后会自动显示。',
    blocked: '尚未生成正文。请先检查输入大小。',
  }[status];
  return (
    <div className="mx-auto flex max-w-64 flex-col items-center gap-3 py-12 text-center text-sm leading-relaxed text-muted-foreground">
      <FileText className="size-8" strokeWidth={1.5} aria-hidden />
      <p>{hint}</p>
    </div>
  );
}

interface Props {
  sessionId: string;
  actor: string;
  participants: ParticipantView[];
  onLocate: (messageId: string) => void;
  onClose: () => void;
}

export function SessionMinutesSidebar({ sessionId, actor, participants, onLocate, onClose }: Props) {
  const [settings, setSettings] = useState(false);
  const { data, error, starting, start, invalidate } = useSessionMinutes(sessionId, actor);
  const names = useMemo(() => new Map(participants.map(p => [p.actorId, p.name])), [participants]);
  const status = data?.status;
  const reviewCount = data?.blocks.filter(block => block.recovery).length ?? 0;
  const settledWithGaps = reviewCount > 0 && (status === 'complete' || status === 'observing');
  const restart = status === 'not_started' || status === 'expired' || status === 'blocked';
  return (
    <ResizableWorkspaceSidebar ariaLabel="实时纪要面板" side="right" onDismiss={onClose}
      {...WORKSPACE_RIGHT_PANEL_LAYOUT} className="z-30 border-l border-border bg-card">
      <div className="flex h-full min-h-0 flex-col text-card-foreground">
        <header className="flex shrink-0 items-center gap-1 px-4 pt-3">
          <h3 className="mr-auto flex items-center gap-2 text-sm font-semibold">
            <FileText className="size-4 text-primary" aria-hidden />实时纪要
          </h3>
          <Button variant="ghost" size="sm" className="gap-1 px-2 text-muted-foreground" aria-expanded={settings}
            onClick={() => setSettings(!settings)}>
            <Bot className="size-4" aria-hidden />入群摘要
            <ChevronDown className={cn('size-3.5', settings && 'rotate-180')} aria-hidden />
          </Button>
          <IconButton label="关闭纪要" icon={<X className="size-4" />} size="sm" onClick={onClose} />
        </header>
        <div className="shrink-0 border-b border-border px-4 pb-3 pt-1.5">
          <div className="flex min-h-8 items-center justify-between gap-2">
            <div role="status" className="flex items-center gap-2 text-xs leading-relaxed text-muted-foreground">
              <span aria-hidden className={cn('size-1.5 shrink-0 rounded-full bg-muted-foreground', {
                'bg-success': !reviewCount && (status === 'complete' || status === 'observing'),
                'bg-primary': status === 'pending',
                'bg-warning': settledWithGaps || status === 'retrying' || status === 'paused',
                'bg-destructive': !!error || status === 'blocked' || status === 'expired',
              })} />
              {settledWithGaps ? (status === 'complete' ? '已记录至会话结束' : '已跟进当前讨论')
                : status ? statusText[status] : error ? '读取失败' : '正在读取纪要'}
            </div>
            {status !== 'complete' && (
              <Button size="sm" variant={restart ? 'primary' : 'outline'} loading={starting} onClick={() => void start()}>
                {restart ? '开启' : status ? '续期' : '开启 / 续期'} 30 分钟
              </Button>
            )}
          </div>
          {reviewCount > 0 && (
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              有 {reviewCount} 处未能自动整理，已保留来源。请核对标记处的原文。
            </p>
          )}
          {data?.limited_coverage && (
            <p className="mt-2 flex items-start gap-1.5 text-xs leading-relaxed text-muted-foreground">
              <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-warning" aria-hidden />覆盖受限，仅包含已持久化的协作记录。
            </p>
          )}
        </div>
        {settings && <MinutesBotSettings key={sessionId} sessionId={sessionId} participants={participants} />}
        <div key={data?.document_id} className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4">
          {error && <p role="alert" className="text-sm text-destructive [overflow-wrap:anywhere]">{error}</p>}
          {data && (data.blocks.length ? (
            <MinutesBlocks names={names} data={data} sessionId={sessionId} actor={actor} onLocate={onLocate} invalidate={invalidate} />
          ) : <EmptyMinutes status={data.status} />)}
        </div>
        <p className="shrink-0 border-t border-border px-4 py-2.5 text-xs leading-relaxed text-muted-foreground">
          仅记录当前身份可见的讨论。AI 生成，点编号核对原文。
        </p>
      </div>
    </ResizableWorkspaceSidebar>
  );
}
