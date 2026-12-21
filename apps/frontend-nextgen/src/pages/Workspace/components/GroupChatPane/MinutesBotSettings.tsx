import { Button, Switch } from '@/components/ui';
import type { ParticipantView } from '@/domain/collaboration';
import { joinBriefPolicy } from '@/services/workspace/sessionMinutesService';
import { useEffect, useState } from 'react';
import { BotBriefDebug } from './BotBriefDebug';

export function JoinBriefSetting({ sessionId }: { sessionId: string }) {
  const [enabled, setEnabled] = useState<boolean>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    let current = true;
    void joinBriefPolicy(sessionId).then(value => {
      if (current) setEnabled(value);
    }).catch(() => {
      // A reader without management permission can still use the manual preview.
      if (current) setEnabled(undefined);
    });
    return () => { current = false; };
  }, [sessionId]);

  if (enabled === undefined) return null;
  const toggle = async (next: boolean) => {
    setSaving(true);
    setError(false);
    try {
      setEnabled(await joinBriefPolicy(sessionId, next));
    } catch {
      setError(true);
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-sm font-medium">
        新 Bot 入群摘要
        <Switch aria-label="新 Bot 入群摘要" size="sm" checked={enabled} loading={saving} onCheckedChange={toggle} />
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">
        只对之后加入的 Bot 生效。摘要随下一次支持私有上下文的群聊请求交给该 Bot，关闭后取消待发送的摘要。
      </p>
      {error && <p role="alert" className="text-xs text-destructive">未能保存开关，请重新打开设置核对。</p>}
    </div>
  );
}

export function MinutesBotSettings({ sessionId, participants }: { sessionId: string; participants: ParticipantView[] }) {
  const [preview, setPreview] = useState(false);
  return (
    <section aria-label="Bot 入群摘要" className="max-h-[45%] shrink-0 space-y-2 overflow-y-auto border-b border-border px-4 py-3">
      <JoinBriefSetting sessionId={sessionId} />
      <Button variant="outline" size="sm" aria-expanded={preview} onClick={() => setPreview(!preview)}>
        {preview ? '收起预览' : '按历史消息预览摘要'}
      </Button>
      {preview && <BotBriefDebug sessionId={sessionId} participants={participants} />}
    </section>
  );
}
