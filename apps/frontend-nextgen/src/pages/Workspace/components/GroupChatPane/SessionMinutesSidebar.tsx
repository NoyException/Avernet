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
import { JoinBriefSetting, MinutesBlocks, minutesStatus } from './MinutesBlocks';

export function SessionMinutesSidebar({ sessionId, actor, participants, onLocate, onClose }: {
  onLocate: (messageId: string) => void;
  sessionId: string; actor: string; participants: ParticipantView[]; onClose: () => void;
}) {
  const [debug, setDebug] = useState(false);
  const { data, error, loading, start, invalidate } = useSessionMinutes(sessionId, actor);
  return (
    <ResizableWorkspaceSidebar ariaLabel="实时纪要面板" side="right" onDismiss={onClose}
      {...WORKSPACE_RIGHT_PANEL_LAYOUT} className="z-30 border-l border-border bg-card">
      <div className="flex h-full min-h-0 flex-col">
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-border px-4">
          <h3 className="m-0 text-sm font-medium">实时纪要</h3>
          <IconButton label="关闭纪要" icon={<X className="size-4" />} variant="ghost" size="sm" onClick={onClose} />
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
          <p className="text-xs text-muted-foreground">仅记录当前身份可见的讨论。发言反映当时的判断，可查看原文核对。</p>
          <Button variant="outline" disabled={loading} onClick={() => void start()}>
            {loading ? <Spin className="py-0" /> : null}开启 / 续期（30分钟）
          </Button>
          <JoinBriefSetting sessionId={sessionId} />
          <Button variant="ghost" onClick={() => setDebug(!debug)} aria-expanded={debug}>调试：Bot入群摘要</Button>
          {debug ? <BotBriefDebug sessionId={sessionId} participants={participants} /> : null}
          {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
          {data ? (
            <div className="text-xs text-muted-foreground" aria-live="polite">
              <p>已读取 #{data.observed_through_seq} · 已提取 #{data.extracted_through_seq} · 已成稿 #{data.rendered_through_seq}</p>
              <p>Evidence {data.evidence_count} 条 · 版本 {data.revision} · {minutesStatus(data.status)}</p>
              {data.limited_coverage ? <p>覆盖受限，仅包含已启用持久化的协作记录。</p> : null}
            </div>
          ) : null}
          {data?.blocks?.length ? <MinutesBlocks key={JSON.stringify([sessionId, actor, data.document_id, data.revision])}
            names={new Map(participants.map(p => [p.actorId, p.name]))}
            data={data} sessionId={sessionId} actor={actor} onLocate={onLocate} invalidate={invalidate} /> : <>
          {data?.fixed_markdown ? <section aria-label="固定纪要"><MinutesMarkdown text={data.fixed_markdown} /></section> : null}
          {data?.editable_markdown ? <section aria-label="编辑中纪要" className="border-t border-dashed border-border pt-3">
            <p className="text-xs text-muted-foreground">以下为可修订尾段</p><MinutesMarkdown text={data.editable_markdown} />
          </section> : null}
          </>}
        </div>
      </div>
    </ResizableWorkspaceSidebar>
  );
}
