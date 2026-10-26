import { Button, IconButton } from '@/components/ui';
import { Spin } from '@/components/ui/Spin';
import { WORKSPACE_RIGHT_PANEL_LAYOUT } from '@/components/Workspace/workspacePanelLayout';
import { useSessionMinutes } from '@/pages/Workspace/hooks/useSessionMinutes';
import { X } from 'lucide-react';
import { useState } from 'react';
import type { ParticipantView } from '@/domain/collaboration';
import { BotBriefDebug } from './BotBriefDebug';
import { ResizableWorkspaceSidebar } from '../ResizableWorkspaceSidebar';
import { MinutesMarkdown } from './MinutesMarkdown';

export function SessionMinutesSidebar({ sessionId, actor, participants, onClose }: {
  sessionId: string; actor: string; participants: ParticipantView[]; onClose: () => void;
}) {
  const [debug, setDebug] = useState(false);
  const { data, error, loading, start } = useSessionMinutes(sessionId, actor);
  return (
    <ResizableWorkspaceSidebar ariaLabel="实时纪要面板" side="right" onDismiss={onClose}
      {...WORKSPACE_RIGHT_PANEL_LAYOUT} className="z-30 border-l border-border bg-card">
      <div className="flex h-full min-h-0 flex-col">
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-border px-4">
          <h3 className="m-0 text-sm font-medium">实时纪要</h3>
          <IconButton label="关闭纪要" icon={<X className="size-4" />} variant="ghost" size="sm" onClick={onClose} />
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
          <p className="text-xs text-muted-foreground">仅汇总当前身份有权查看的持久化消息。开启后后台持续生成；不会向群聊发送消息。</p>
          <Button variant="outline" disabled={loading} onClick={() => void start()}>
            {loading ? <Spin className="py-0" /> : null}开启 / 续期（30分钟）
          </Button>
          <Button variant="ghost" onClick={() => setDebug(!debug)} aria-expanded={debug}>调试：Bot入群摘要</Button>
          {debug ? <BotBriefDebug sessionId={sessionId} participants={participants} /> : null}
          {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
          {data ? (
            <div className="text-xs text-muted-foreground" aria-live="polite">
              <p>已读取 #{data.observed_through_seq} · 已提取 #{data.extracted_through_seq} · 已成稿 #{data.rendered_through_seq}</p>
              <p>Evidence {data.evidence_count} 条 · 版本 {data.revision} · {data.status === 'complete' ? '已完成' : data.status === 'not_started' ? '尚未开启' : data.status.startsWith('failed') ? '生成失败，进度未推进' : data.status === 'paused' ? '观察已暂停，请续期' : '实时生成中'}</p>
            </div>
          ) : null}
          {data?.fixed_markdown ? <section aria-label="固定纪要"><MinutesMarkdown text={data.fixed_markdown} /></section> : null}
          {data?.editable_markdown ? <section aria-label="编辑中纪要" className="border-t border-dashed border-border pt-3">
            <p className="text-xs text-muted-foreground">以下为可修订尾段</p><MinutesMarkdown text={data.editable_markdown} />
          </section> : null}
        </div>
      </div>
    </ResizableWorkspaceSidebar>
  );
}
