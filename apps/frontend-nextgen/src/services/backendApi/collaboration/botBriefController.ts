import { backendRequest } from '../httpClient';
import type { BackendApiEnvelope } from '../types';

export interface BotBriefData {
  bot_id: string;
  cutoff_seq: number;
  status: string;
  markdown: string;
  evidence_count: number;
}

export function prepareBotBriefAfter(sessionId: string, botId: string, messageId: string, signal?: AbortSignal) {
  return backendRequest<BackendApiEnvelope<BotBriefData>>(
    `/openapi/v1/collaboration/sessions/${encodeURIComponent(sessionId)}/bot-brief`,
    { method: 'POST', params: { bot_id: botId, after_message_id: messageId }, signal },
  );
}

export function readBotBrief(sessionId: string, botId: string, cutoff: number, signal?: AbortSignal) {
  return backendRequest<BackendApiEnvelope<BotBriefData>>(
    `/openapi/v1/collaboration/sessions/${encodeURIComponent(sessionId)}/bot-brief`,
    { method: 'GET', params: { bot_id: botId, cutoff_seq: cutoff }, signal },
  );
}
