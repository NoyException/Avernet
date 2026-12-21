import { SafeHtml, sanitizeMarkdownHtml } from '@/components/Common/RichContent';
import MarkdownIt from 'markdown-it';
import { MoveHorizontal } from 'lucide-react';
import { memo, useLayoutEffect, useMemo, useRef, useState } from 'react';
import './minutesMarkdown.css';

const markdown = new MarkdownIt({ html: false, breaks: true, linkify: false });
// Generated images must not issue third-party requests when a summary is viewed.
markdown.disable('image');
// The shared sanitizer permits semantic <del>, not markdown-it's default <s>.
markdown.renderer.rules.s_open = () => '<del>';
markdown.renderer.rules.s_close = () => '</del>';

// Scroll the wrapper, not a display:block table. Native table layout lets
// short comparisons use the available width and keeps column headers aligned.
markdown.renderer.rules.table_open = () => '<div><table>';
markdown.renderer.rules.table_close = () => '</table></div>';

// A bounded inner box lets long notes request more width than a number.
// Keep inline tokens on the shared escaped/sanitized rendering path.
markdown.renderer.rules.td_open = (tokens, index, options, _env, renderer) =>
  `${renderer.renderToken(tokens, index, options)}<span>`;
markdown.renderer.rules.td_close = (tokens, index, options, _env, renderer) =>
  `</span>${renderer.renderToken(tokens, index, options)}`;

export const MinutesMarkdown = memo(function MinutesMarkdown({ text }: { text: string }) {
  const html = useMemo(() => sanitizeMarkdownHtml(markdown.render(text)), [text]);
  const container = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(false);
  useLayoutEffect(() => {
    if (!container.current) return;
    // SafeHtml deliberately drops arbitrary HTML attributes. Only decorate the
    // renderer's own scroll boxes, never accept focus settings from the model.
    const boxes = Array.from(container.current.querySelectorAll('table'), table => table.parentElement!);
    const measure = () => {
      let overflow = false;
      for (const box of boxes) {
        if (box.scrollWidth > box.clientWidth + 1) {
          box.tabIndex = 0;
          box.setAttribute('aria-label', '可横向滚动的纪要表格');
          box.setAttribute('role', 'region');
          overflow = true;
        } else {
          box.removeAttribute('tabindex');
          box.removeAttribute('aria-label');
          box.removeAttribute('role');
        }
      }
      setWide(overflow);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    boxes.forEach(box => observer.observe(box));
    return () => observer.disconnect();
  }, [html]);

  const content = <SafeHtml html={html} className="markdown-body minutes-markdown min-w-0 text-sm" />;
  if (!html.includes('<table>')) return content;
  return (
    <div ref={container} className="min-w-0">
      {content}
      {wide && <p className="mt-1.5 flex items-center gap-1 text-xs text-muted-foreground">
        <MoveHorizontal className="size-3.5" aria-hidden />左右滚动查看完整表格
      </p>}
    </div>
  );
});
