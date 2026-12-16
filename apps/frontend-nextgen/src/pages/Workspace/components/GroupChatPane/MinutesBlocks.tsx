import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui';
import {
  joinBriefPolicy, minutesSources, type MinutesCitation, type SessionMinutesData,
} from '@/services/workspace/sessionMinutesService';
import { MinutesMarkdown } from './MinutesMarkdown';

const eventLabels = new Map([
  ['output', '节点产出（不等于验收通过）'],
  ['input_request', '待人类确认'],
  ['input_response', '人类回复'],
  ['published', '公开发布'],
]);

export function minutesStatus(status: string) {
  switch (status) {
    case 'complete': return '已完成';
    case 'not_started': return '尚未开启';
    case 'observing': return '已追上当前讨论';
    case 'paused': return '观察已暂停，请续期';
    case 'blocked': return '输入超过容量，处理后请重新开启';
    case 'retrying': return '暂时失败，后台正在重试';
    case 'expired': return '授权已变化';
    default: return status.startsWith('failed') ? '生成失败，进度未推进' : '实时生成中';
  }
}

export function JoinBriefSetting({ sessionId }: { sessionId: string }) {
  const [enabled, setEnabled] = useState<boolean>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    let current = true;
    setEnabled(undefined);
    void joinBriefPolicy(sessionId).then(r => {
      if (current) setEnabled(r.data?.enabled);
    }).catch(() => { if (current) setEnabled(undefined); });
    return () => { current = false; };
  }, [sessionId]);

  if (enabled === undefined) return null;
  const toggle = async () => {
    setSaving(true);
    setError(false);
    try {
      const response = await joinBriefPolicy(sessionId, !enabled);
      if (typeof response.data?.enabled !== 'boolean') throw new Error();
      setEnabled(response.data.enabled);
    } catch {
      setError(true);
    } finally {
      setSaving(false);
    }
  };
  return <div className="space-y-1 border-t border-border pt-3">
    <Button variant="outline" role="switch" aria-checked={enabled} disabled={saving} onClick={() => void toggle()}>
      新 Bot 入群摘要 · {enabled ? '已开启' : '已关闭'}
    </Button>
    <p className="text-xs text-muted-foreground">仅对之后加入本会话的 Bot 生效。摘要生成后，随下一次支持私有上下文的群聊请求交给该 Bot。</p>
    {error ? <p role="alert" className="text-xs text-destructive">未能保存开关，请重新打开面板核对。</p> : null}
  </div>;
}

interface Props {
  data: SessionMinutesData;
  actor: string;
  sessionId: string;
  names?: ReadonlyMap<string, string>;
  onLocate: (id: string) => void;
  invalidate: () => void;
}

export function MinutesBlocks({ data, actor, sessionId, names, onLocate, invalidate }: Props) {
  const [open, setOpen] = useState<number>();
  const [rows, setRows] = useState<MinutesCitation[]>();
  const active = useRef<AbortController>();
  useEffect(() => () => active.current?.abort(), []);
  const show = async (block: number) => {
    active.current?.abort();
    setRows(undefined);
    if (block === open) {
      setOpen(undefined);
      return;
    }
    setOpen(block);
    const request = new AbortController();
    active.current = request;
    try {
      const result = await minutesSources(sessionId, actor, data.document_id, data.revision, block, request.signal);
      if (!result.data) throw new Error();
      if (!request.signal.aborted) setRows(result.data);
    } catch {
      if (!request.signal.aborted) invalidate();
    }
  };

  return <div className="space-y-3">
    {data.blocks.map((block, index) => (
      <section key={index} aria-label={block.fixed ? '固定纪要' : '编辑中纪要'}>
        {!block.fixed && (!index || data.blocks[index - 1].fixed) ?
          <p className="mb-2 border-t border-dashed border-border pt-3 text-xs text-muted-foreground">以下为可修订尾段</p> : null}
        <MinutesMarkdown text={block.markdown} />
        <button type="button" aria-expanded={open === index} className="text-xs text-primary hover:underline"
          onClick={() => void show(index)}>{open === index ? '收起来源' : '查看来源'}</button>
        {open === index ? <div className="mt-1 rounded-md bg-muted p-2 text-xs" aria-live="polite">
          {rows ? rows.map(row => (
            <button type="button" key={row.seq} onClick={() => onLocate(row.event_id)}
              className="block w-full break-all py-1 text-left hover:underline">
              <span className="font-medium" title={row.speaker}>{names?.get(row.speaker) || row.speaker_name || row.speaker}</span>
              {' · '}{new Date(row.occurred_at).toLocaleString()}{' · #'}{row.seq}
              {row.context ? ' · 相关前文' : ''}
              {row.activity ? <span> · {eventLabels.get(row.activity.event) || '协作事件'}</span> : null}
              {row.activity?.node ? <> · {row.activity.run_id} / {row.activity.node[0]}（第 {row.activity.node[1]} 次）</> : null}
              <span className="block whitespace-pre-wrap text-muted-foreground">{row.text}</span>
            </button>
          )) : '正在读取来源…'}
        </div> : null}
      </section>
    ))}
  </div>;
}
