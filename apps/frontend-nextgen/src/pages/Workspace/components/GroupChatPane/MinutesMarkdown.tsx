import { SafeHtml } from '@/assets/TaskPanel/SafeHtml';
import { sanitizeMarkdownHtml } from '@/assets/TaskPanel/sanitizeHtml';
import MarkdownIt from 'markdown-it';
import { useMemo } from 'react';
import './minutesMarkdown.css';

const markdown = new MarkdownIt({ html: false, breaks: true, linkify: false });
// Generated images must not issue third-party requests when a summary is viewed.
markdown.disable('image');
// The shared sanitizer permits semantic <del>, not markdown-it's default <s>.
markdown.renderer.rules.s_open = () => '<del>';
markdown.renderer.rules.s_close = () => '</del>';

export function MinutesMarkdown({ text }: { text: string }) {
  const html = useMemo(() => sanitizeMarkdownHtml(markdown.render(text)), [text]);
  return <SafeHtml html={html} className="markdown-body minutes-markdown min-w-0 text-sm" />;
}
