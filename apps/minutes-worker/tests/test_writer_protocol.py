import json
import unittest
from unittest.mock import patch
from minutes_worker import writer
from minutes_worker.markdown_units import markdown_units
from writer_helpers import block, reply


class WriterProtocolTests(unittest.TestCase):
    def parse(self, *blocks):
        return writer.parse_reply(reply(*blocks), {'e1','e2'}, ['e2'])

    def example(self):
        text = writer.SYSTEM.split('示例输入：',1)[1]
        source, output = text.split('示例输出：',1)
        return json.loads(source), output.split('示例结束。',1)[0].strip()

    def test_prompt_example_conforms_to_the_only_selected_protocol(self):
        source, output = self.example()
        allowed = {e['evidence_id'] for role in ('TAIL_SUPPORT','NEW_UPDATES','REFERENCE_ONLY')
                   for e in source.get(role,[])}
        new = [e['evidence_id'] for e in source['NEW_UPDATES']]
        blocks = writer.parse_reply(output,allowed,new)
        self.assertEqual(len(blocks),5)
        self.assertEqual([u['kind'] for u in markdown_units(writer.body(blocks))],
                         ['paragraph','table','paragraph','list','paragraph'])
        self.assertEqual(writer.parse_reply(json.dumps(dict(tail_blocks=source['TAIL_BLOCKS'])),allowed,[]),
                         source['TAIL_BLOCKS'])

    def test_example_shows_many_to_many_support_without_topic_sized_blocks(self):
        source, output = self.example()
        allowed = {e['evidence_id'] for role in ('TAIL_SUPPORT','NEW_UPDATES') for e in source[role]}
        blocks = writer.parse_reply(output,allowed,[e['evidence_id'] for e in source['NEW_UPDATES']])
        self.assertEqual(blocks[0],source['TAIL_BLOCKS'][0])
        self.assertIn('| A | 通过 |',blocks[1]['markdown'])
        self.assertIn('| B | 未通过 |',blocks[1]['markdown'])
        self.assertEqual(blocks[1]['evidence_ids'],['ev_plan','ev_update'])
        self.assertEqual([b['evidence_ids'] for b in blocks[2:]], [['ev_update']]*3)
        self.assertTrue(blocks[2]['markdown'].rstrip().endswith('：'))
        self.assertEqual(blocks[3]['markdown'].strip().splitlines(),['- PDF。','- 数据表。'])
        self.assertIn('周四前',blocks[4]['markdown'])
        self.assertTrue(all(b['markdown'].endswith('\n\n') for b in blocks[:-1]))

    def test_same_topic_paragraph_and_list_are_separate_units_even_with_shared_support(self):
        blocks = [block('## 检查\n\n开始复核。\n\n','e2'),
                  block('- 检查第一项。\n\n- 检查第二项。','e1','e2')]
        self.assertEqual(self.parse(*blocks),blocks)
        with self.assertRaises(ValueError):
            self.parse(block(writer.body(blocks),'e1','e2'))
        with self.assertRaises(ValueError):
            self.parse(block('- 检查第一项。\n\n','e1'),block('- 检查第二项。','e2'))

    def test_complete_units_preserve_exact_text_and_source_mapping(self):
        blocks = [block('## 预算\n\n预算800元。\n\n','e1'),
                  block('| 项目 | 状态 |\n|---|---|\n| 内衬 | 通过 |\n\n','e2'),
                  block('```python\nprint(1)\n```','e1','e2')]
        self.assertEqual(self.parse(*blocks), blocks)
        self.assertEqual(writer.support(blocks), ['e1','e2'])

    def test_single_outer_markdown_fence_is_tolerated(self):
        text = reply(block('检查已通过。','e2'))
        expected = writer.parse_reply(text, {'e1','e2'}, ['e2'])
        for wrapped in ('```json\n'+text+'\n```', '```json\n'+text, '```\n'+text+'\n```'):
            with self.subTest(wrapped=wrapped[:12]):
                self.assertEqual(writer.parse_reply(wrapped, {'e1','e2'}, ['e2']), expected)

    def test_unrelated_prose_around_json_is_still_rejected(self):
        text = reply(block('检查已通过。','e2'))
        for wrapped in ('说明：\n'+text, text+'\n以上。', '```json\n'+text+'\n以上。',
                        '```json\n'+text+'\n```\n以上。'):
            with self.subTest(wrapped=wrapped[:12]), self.assertRaises(ValueError):
                writer.parse_reply(wrapped, {'e1','e2'}, ['e2'])

    def test_shape_references_and_legacy_body_are_rejected(self):
        good = block('检查已通过。','e2')
        bad = ['BODY:\n检查已通过。', '{}', '{"tail_blocks":[]}',
               json.dumps(dict(tail_blocks=[None])),
               reply(dict(good,extra=True)), reply(block('', 'e2')),
               reply(block('检查\r\n通过。','e2')), reply(block('检查通过。')),
               reply(block('检查通过。','e2','e2')), reply(block('检查通过。','hidden')),
               reply(block('检查通过。','e1')), reply(dict(good,evidence_ids='e2'))]
        for index, text in enumerate(bad):
            with self.subTest(case=index), self.assertRaises(ValueError):
                writer.parse_reply(text, {'e1','e2'}, ['e2'])

    def test_independent_units_cannot_share_one_coarse_source_block(self):
        with self.assertRaises(ValueError):
            self.parse(block('第一项。\n\n第二项。','e1','e2'))

    def test_program_supplies_paragraph_separators_without_changing_contents_or_ids(self):
        for separator in ('','\n','\n\n','\n\n\n'):
            source = [block('第一段。'+separator,'e1'),block('第二段。','e2')]
            with self.subTest(separator=separator):
                result = self.parse(*source)
                self.assertEqual(result[0],block('第一段。'+separator+'\n'*max(0,2-len(separator)),'e1'))
                self.assertEqual(result[1],source[1])
                self.assertEqual(source[0]['markdown'],'第一段。'+separator)
                self.assertEqual(writer.parse_reply(reply(*result),{'e1','e2'},['e2']),result)

    def test_boundary_padding_preserves_code_indentation_hard_breaks_and_internal_blank_lines(self):
        source = [block('第一行  \n第二行  ','e1'),
                  block('```python\n    print(1)\n\n```','e2'),
                  block('- 第一项\n\n- 第二项','e1','e2')]
        result = self.parse(*source)
        self.assertEqual([b['markdown'] for b in result],
                         [source[0]['markdown']+'\n\n',source[1]['markdown']+'\n\n',source[2]['markdown']])
        self.assertEqual([u['kind'] for u in markdown_units(writer.body(result))],['paragraph','fence','list'])

    def test_program_separates_complete_table_from_following_paragraph(self):
        source = [block('| 项目 | 值 |\n|---|---|\n| A | 5 |','e1'),block('检查完成。','e2')]
        result = self.parse(*source)
        self.assertEqual(result[0]['markdown'],source[0]['markdown']+'\n\n')
        self.assertEqual([u['kind'] for u in markdown_units(writer.body(result))],['table','paragraph'])

    def test_rendered_reply_still_obeys_capacity_after_boundary_padding(self):
        text = reply(block('第一段。','e1'),block('第二段。','e2'))
        with patch.object(writer,'MESSAGE_BYTES',len(text.encode())):
            with self.assertRaisesRegex(ValueError,'capacity'):
                writer.parse_reply(text,{'e1','e2'},['e2'])

    def test_adjacent_complete_tables_remain_distinct_but_table_row_fragments_are_rejected(self):
        table = '| 项目 | 值 |\n|---|---|\n| A | 5 |'
        result = self.parse(block(table,'e1'),block(table,'e2'))
        self.assertEqual([u['kind'] for u in markdown_units(writer.body(result))],['table','table'])
        for separator in ('','\n'):
            with self.subTest(separator=separator), self.assertRaises(ValueError):
                self.parse(block('| 项目 | 值 |\n|---|---|'+separator,'e1'),block('| A | 5 |','e2'))

    def test_existing_explicit_table_paragraph_separation_is_preserved(self):
        for paragraph in ('配置值为 A|B。','| 这是独立的管道文本 |'):
            source = [block('| 项目 | 值 |\n|---|---|\n| A | 5 |\n\n','e1'),block(paragraph,'e2')]
            with self.subTest(paragraph=paragraph):
                self.assertEqual(self.parse(*source),source)

    def test_table_list_and_code_cannot_be_split_across_source_blocks(self):
        for parts in [('| 项目 | 值 |\n|---|---|\n','| A | 5 |'),
                      ('- 第一项\n','- 第二项'),
                      ('```python\n','print(1)\n```')]:
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                self.parse(block(parts[0],'e1'),block(parts[1],'e2'))

    def test_unclosed_fences_and_orphan_headings_are_rejected(self):
        for text in ('```python\nprint(1)', '~~~\ncode', '- 项目\n  ```python\n  print(1)',
                     '## 只有标题', '正文。\n\n## 未附着标题'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.parse(block(text,'e1','e2'))
        self.assertEqual(self.parse(block('- 项目\n  ```python\n  print(1)\n  ```','e2')),
                         [block('- 项目\n  ```python\n  print(1)\n  ```','e2')])

    def test_new_evidence_must_have_a_destination(self):
        with self.assertRaisesRegex(ValueError, 'missing'):
            writer.parse_reply(reply(block('已有内容。','e1')), {'e1','e2'}, ['e2'])

    def test_freezing_releases_fixed_only_support_but_keeps_shared_support(self):
        blocks = [block(f'## 项目{i}\n\n第{i}项。\n\n',f'e{i}') for i in range(1,7)]
        blocks[-1]['evidence_ids'].append('e1')
        fixed, tail = writer.split(blocks)
        self.assertTrue(fixed)
        self.assertGreaterEqual(len(writer.body(tail).splitlines()),12)
        self.assertEqual(writer.body(fixed)+writer.body(tail),writer.body(blocks))
        self.assertIn('e1',writer.support(tail))
        self.assertNotIn('e2',writer.support(tail))

    def test_long_table_is_kept_whole_even_when_it_exceeds_twelve_lines(self):
        blocks = [block('背景说明。\n\n','e1'),
                  block('## 检查\n\n| 项目 | 值 |\n|---|---|\n'+''.join('| A | 5 |\n' for _ in range(20)),'e2')]
        fixed, tail = writer.split(blocks)
        self.assertEqual(fixed,blocks[:1])
        self.assertEqual(tail,blocks[1:])


if __name__ == '__main__':
    unittest.main()
