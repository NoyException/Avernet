"""Fast offline tests for the delivery renderer."""
import json
import unittest
from report_ui import data_script, layout, markdown, table
from verify_handoff import Page


class ReportToolingTests(unittest.TestCase):
    def test_markdown_escapes_source_html_and_renders_tables_and_fences(self):
        result=markdown('# 标题\n\n<script>alert(1)</script>\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```py\nprint("<x>")\n```')
        self.assertIn('<h1>标题</h1>',result)
        self.assertIn('<table>',result)
        self.assertIn('&lt;script&gt;',result)
        self.assertNotIn('<script>',result)
        self.assertIn('print(&quot;&lt;x&gt;&quot;)',result)

    def test_inline_data_cannot_close_script_and_roundtrips(self):
        value={'frames':[{'fixed_html':'</script><script>unsafe</script>','tail_html':'&'}]}
        text=data_script(value)
        self.assertEqual(text.count('</script>'),1)
        parser=Page();parser.feed(text)
        self.assertEqual(json.loads(parser.data),value)

    def test_nested_page_uses_relative_local_assets(self):
        page=layout('会话','<p>正文</p>',depth=2,script=True)
        parser=Page();parser.feed(page)
        self.assertIn('../../assets/style.css',parser.links)
        self.assertIn('../../assets/session.js',parser.links)
        self.assertIn("default-src 'none'",page)
        self.assertNotIn('http://',page)

    def test_table_escapes_headers(self):
        self.assertIn('&lt;header&gt;',table(['<header>'],[['ok']]))


class PresentationTests(unittest.TestCase):
    def fixture(self):
        return dict(human=dict(complete=10),bot=dict(bcs_ready=10),long=dict(evidence=10004,points=[
            dict(evidence_consumed=2,hot_bytes=229),dict(evidence_consumed=100,hot_bytes=330),
            dict(evidence_consumed=1000,hot_bytes=345),dict(evidence_consumed=10004,hot_bytes=369)]))

    def test_presentation_has_ten_addressable_diagram_slides(self):
        from report_slides import presentation,TOPICS
        text=presentation(self.fixture());page=Page();page.feed(text)
        self.assertEqual(len(TOPICS),10)
        self.assertTrue(all('slide-'+str(i) in page.ids for i in range(1,11)))
        self.assertEqual(text.count('class="slide active"'),1)
        for name in ('overview-map','lane-board','extract-board','window-demo','freeze-demo','budget-demo',
                     'brief-demo','recovery-flow','system-map','proof-metrics'):
            self.assertIn('class="'+name+'"',text)
        self.assertIn('assets/deck.js',page.links)
        self.assertIn('assets/deck.css',page.links)

    def test_presentation_quotes_measured_state_not_a_made_up_size(self):
        from report_slides import presentation
        values=self.fixture();values['long']['points'][-1]['hot_bytes']=417
        text=presentation(values)
        self.assertIn('417B',text)
        self.assertNotIn('369B',text)
        self.assertIn('10004条Evidence下热document417字节',text)
        self.assertIn('脚本Writer实验',text)
        self.assertNotIn('历史检索',text)

    def test_presentation_diagrams_explain_many_to_many_support_and_real_retry_steps(self):
        from report_slides import presentation
        text=presentation(self.fixture())
        self.assertIn('B / C 只支持固定区',text)
        self.assertIn('固定区和尾段共享',text)
        self.assertEqual(text.count('等5秒'),2)
        self.assertEqual(text.count('等10秒'),1)
        self.assertIn('容量阻塞',text)
        self.assertIn('body class="presentation-page"',text)

    def test_visibility_lane_diagram_explains_segmentation_and_permission_direction(self):
        from report_slides import presentation, TOPICS
        text=presentation(self.fixture())
        for phrase in ('lane是受众一致的权限分道', '同lane不跨段合并', '② M2 + M3', '③ M4', '④ M5',
                       '公开 M1 / M4 → 私密 M5', '私密 M2 / M3 → 公开 M4',
                       'NEW受众 ⊆ HISTORY受众', '已记录的上下文',
                       '不从lane名称推断权限', '缺少受众信息时，仅用同lane前文'):
            self.assertIn(phrase,text)
        self.assertIn('1 / '+str(len(TOPICS)),text)
        self.assertIn('max="'+str(len(TOPICS))+'"',text)
        self.assertIn('10 / 10',text)
        self.assertNotIn(' / 11</small>',text)

    def test_home_visual_and_optional_style_stay_local(self):
        from report_slides import home_visual
        page=Page();page.feed(layout('首页',home_visual(),extra_styles=('assets/deck.css',)))
        self.assertIn('assets/deck.css',page.links)
        self.assertIn('implementation.html',page.links)
        self.assertTrue(all(not link.startswith(('http:','https:')) for link in page.links))


if __name__=='__main__':
    unittest.main()
