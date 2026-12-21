import { backendRequest, type BackendRequestOptions } from '../httpClient';
import { isEnvelopeSuccessAnyDialect, type BackendApiEnvelope } from '../types';

interface MinutesView {
  sessionId: string;
  actor: string;
}

const statuses = ['not_started', 'pending', 'observing', 'paused', 'complete', 'blocked', 'retrying', 'expired'] as const;

export interface SessionMinutesData {
  /** The view and revision together bind all zero-based block positions. */
  document_id: string;
  revision: number;
  status: typeof statuses[number];
  blocks: { markdown: string; fixed: boolean; recovery?: 'source' | 'evidence' }[];
  limited_coverage: boolean;
}

export interface MinutesCitation {
  text: string;
  event_id: string;
  seq: number;
  speaker: string;
  speaker_name?: string;
  occurred_at: number;
  context: boolean;
  activity: {
    run_id: string;
    node?: [string, number] | null;
    event: string;
    loop_path?: { loop_id: string; iteration: number; max_iterations: number }[];
  } | null;
}

// These routes use the authenticated principal, not an injected user_id. The
// panel handles errors inline, including repeated polls and a denied policy GET.
async function request<T>(sessionId: string, path: string, options: BackendRequestOptions): Promise<T> {
  const response = await backendRequest<BackendApiEnvelope<T>>(
    `/openapi/v1/collaboration/sessions/${encodeURIComponent(sessionId)}/minutes${path}`,
    { ...options, injectUserId: false, suppressErrorNotification: true },
  );
  if (!isEnvelopeSuccessAnyDialect(response) || response.data === undefined || response.data === null) {
    throw new Error('无法读取纪要响应');
  }
  return response.data;
}

function validDocument(doc: SessionMinutesData) {
  if (typeof doc.document_id !== 'string' || !Number.isSafeInteger(doc.revision) || doc.revision < 0 ||
      !statuses.includes(doc.status) || typeof doc.limited_coverage !== 'boolean' || !Array.isArray(doc.blocks)) return false;
  if (doc.status === 'expired' || doc.status === 'not_started') return doc.blocks.length === 0;
  if (!doc.document_id && doc.blocks.length) return false;

  // Filtering malformed blocks would shift subsequent citation indices. Reject
  // the whole response instead, including a frozen block after the editable tail.
  return doc.blocks.every((block, i) => {
    if (typeof block?.markdown !== 'string' || typeof block.fixed !== 'boolean') return false;
    if (block.recovery !== undefined && (!block.fixed || !['source', 'evidence'].includes(block.recovery))) return false;
    return block.fixed ? i === 0 || doc.blocks[i - 1].fixed : doc.status !== 'complete';
  });
}

export async function sessionMinutes({ sessionId, actor }: MinutesView, action: 'read' | 'start', signal: AbortSignal) {
  const doc = await request<SessionMinutesData>(sessionId, '', {
    method: action === 'start' ? 'POST' : 'GET', params: { view_bot_id: actor }, signal,
  });
  if (!validDocument(doc)) throw new Error('纪要格式异常，正在重新读取');
  return doc;
}

type SourceLookup = MinutesView & Pick<SessionMinutesData, 'document_id' | 'revision'> & { block: number };

function validCitation(row: MinutesCitation) {
  if (typeof row?.text !== 'string' || typeof row.event_id !== 'string' || !row.event_id ||
      typeof row.speaker !== 'string' || (row.speaker_name !== undefined && typeof row.speaker_name !== 'string') ||
      !Number.isSafeInteger(row.seq) || !Number.isSafeInteger(row.occurred_at) || typeof row.context !== 'boolean') return false;
  if (row.activity === null) return true;
  if (typeof row.activity?.run_id !== 'string' || typeof row.activity.event !== 'string') return false;
  const { node, loop_path } = row.activity;
  if (node !== null && node !== undefined &&
      (!Array.isArray(node) || node.length !== 2 || typeof node[0] !== 'string' || !Number.isSafeInteger(node[1]))) return false;
  if (loop_path === undefined) return true;
  return Array.isArray(loop_path) && loop_path.every(frame =>
    typeof frame?.loop_id === 'string' && Number.isSafeInteger(frame.iteration) && Number.isSafeInteger(frame.max_iterations));
}

export async function minutesSources({ sessionId, actor, document_id, revision, block }: SourceLookup, signal: AbortSignal) {
  const rows = await request<MinutesCitation[]>(sessionId, '/sources', {
    method: 'GET', params: { view_bot_id: actor, document_id, revision, block }, signal,
  });
  if (!Array.isArray(rows) || !rows.length || !rows.every(validCitation)) {
    throw new Error('纪要来源不完整');
  }
  return rows;
}

export async function joinBriefPolicy(sessionId: string, enabled?: boolean) {
  const data = await request<{ enabled: boolean }>(sessionId, '/join-brief',
    enabled === undefined ? { method: 'GET' } : { method: 'POST', data: { enabled } });
  if (typeof data.enabled !== 'boolean') throw new Error('无法确认入群摘要设置');
  return data.enabled;
}
