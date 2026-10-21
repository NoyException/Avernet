/** @jest-environment jsdom */
import { render, screen } from '@testing-library/react';
import { MinutesMarkdown } from '../src/pages/Workspace/components/GroupChatPane/MinutesMarkdown';

const sample = `# 店庆纪要

## 待办

- **品质不变**
  - *护理套餐*

1. 核对库存
2. 确认交期

> 采购尚未执行

---

| 事项 | 负责人 |
| --- | --- |
| 库存 | 小林 |

行内代码：\`pending\`

\`\`\`text
待验收
\`\`\`

~~已取消~~

[查看方案](https://example.org/plan)
`;

test('preserves semantic Markdown and attaches project typography to both regions', () => {
  const { container, rerender } = render(<MinutesMarkdown text={sample} />);
  expect(container.firstElementChild?.classList.contains('markdown-body')).toBe(true);
  expect(container.firstElementChild?.classList.contains('minutes-markdown')).toBe(true);
  expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('店庆纪要');
  expect(screen.getByRole('heading', { level: 2 }).textContent).toBe('待办');
  for (const tag of ['ul', 'ol', 'strong', 'em', 'blockquote', 'hr', 'table', 'thead', 'tbody', 'th', 'td', 'pre', 'code', 'del']) {
    expect(container.querySelector(tag)).not.toBeNull();
  }
  expect(screen.getByRole('link').getAttribute('rel')).toContain('noopener');
  rerender(<MinutesMarkdown text="### 更新后的尾段" />);
  expect(screen.getByRole('heading', { level: 3 }).textContent).toBe('更新后的尾段');
  expect(container.querySelector('table')).toBeNull();
});

test('does not enable raw HTML, external images or unsafe links for formatting', () => {
  const { container } = render(<MinutesMarkdown text={'<script>alert(1)</script>\n\n![x](https://example.org/pixel.png)\n\n[x](javascript:alert(1))'} />);
  expect(container.querySelector('script, img, iframe')).toBeNull();
  expect(container.querySelector('[href^="javascript:"]')).toBeNull();
});
