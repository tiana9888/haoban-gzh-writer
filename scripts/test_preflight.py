#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读预检回归测试：python3 -B -m unittest discover -s scripts -p test_preflight.py。"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from preflight import inspect_text, main


def article(body="这是一段有效的正文。", title="健康记录"):
    return f"# {title}\n\n{body}\n"


class PreflightTests(unittest.TestCase):
    def rules(self, result, bucket="hard"):
        return [item["rule"] for item in result[bucket]]

    def test_standard_markdown_needs_no_wrapper(self):
        result = inspect_text(article())
        self.assertFalse(result["hard"])
        self.assertEqual(result["status"], "review_required")

    def test_wrapped_delivery_ignores_pollution(self):
        text = "## 选题评估\n不是理由，而是污染。\n## 标题备选\n1. 健康记录\n# 健康记录\n## 正文\n正常正文。\n## 交付说明\n1. 不是原因，而是结果。\n我已完成。"
        result = inspect_text(text)
        self.assertFalse(result["hard"])
        self.assertTrue(result["metrics"]["wrapped"])

    def test_sources_are_excluded(self):
        result = inspect_text(article() + "## 参考来源\n[1] 我整理的资料。\n不是甲，而是乙。")
        self.assertFalse(result["hard"])

    def test_inline_source_heading_does_not_truncate(self):
        result = inspect_text(article("正文中提及 ## 参考来源 并不结束。\n我继续讲述。"))
        self.assertIn("W1", self.rules(result))

    def test_heading_prefix_does_not_truncate(self):
        result = inspect_text(article("## 参考来源的整理方法\n我继续讲述。"))
        self.assertIn("W1", self.rules(result))

    def test_wrapper_substring_does_not_extract(self):
        result = inspect_text(article("文字中的 ## 正文 不算包装。\n我继续讲述。"))
        self.assertFalse(result["metrics"]["wrapped"])
        self.assertIn("W1", self.rules(result))

    def test_bold_source_label_excludes_tail(self):
        result = inspect_text(article() + "**参考来源**\n[1] 资料\n我记录。")
        self.assertFalse(result["hard"])

    def test_original_line_numbers(self):
        result = inspect_text("## 选题评估\n说明\n# 健康记录\n## 正文\n正常正文。\n\n我认为。\n1、步骤。\n先别急。")
        locations = {item["rule"]: item["line"] for item in result["hard"]}
        self.assertEqual(locations, {"W1": 7, "G2": 8, "R1": 9})

    def test_multiline_paragraph_is_one(self):
        result = inspect_text(article("第一行软换行\n第二行继续。\n\n另一段。"))
        self.assertEqual(result["metrics"]["paragraphs"], 2)

    def test_multiline_r1(self):
        result = inspect_text(article("不是条件\n而是结果。"))
        self.assertIn("R1", self.rules(result))
        self.assertEqual(next(x["line"] for x in result["hard"] if x["rule"] == "R1"), 3)

    def test_r1_does_not_cross_paragraphs(self):
        result = inspect_text(article("不是这样。\n\n而是另一个句子。"))
        self.assertNotIn("R1", self.rules(result))

    def test_numeric_sequences(self):
        for marker in ["1、", "1. ", "1.", "1)", "（1）", "(1)", "[1]", "【1】"]:
            with self.subTest(marker=marker):
                self.assertIn("G2", self.rules(inspect_text(article(marker + "检查情况。"))))

    def test_markdown_bullets(self):
        for marker in ["- ", "+ ", "* "]:
            with self.subTest(marker=marker):
                self.assertIn("G2", self.rules(inspect_text(article(marker + "检查情况。"))))

    def test_bold_sequences(self):
        for value in ["**1、检查**", "**（一）检查**", "**①检查**", "**1.** 检查"]:
            with self.subTest(value=value):
                self.assertIn("G2", self.rules(inspect_text(article(value))))

    def test_unicode_sequences(self):
        for marker in ["①", "⑳", "㉑", "㊿", "❶", "（一）", "一、", "１．", "Ⅰ、"]:
            with self.subTest(marker=marker):
                self.assertIn("G2", self.rules(inspect_text(article(marker + "检查情况。"))))

    def test_inline_sequences(self):
        for value in ["操作分为①检查②记录。", "步骤：1、检查；2、记录。", "第一，检查。"]:
            with self.subTest(value=value):
                self.assertIn("G2", self.rules(inspect_text(article(value))))

    def test_inline_citation_is_not_ignored(self):
        self.assertIn("G2", self.rules(inspect_text(article("正文[1]继续。"))))

    def test_reference_line_inside_body_not_ignored(self):
        self.assertIn("G2", self.rules(inspect_text(article("[1] 正文，不是参考区。"))))

    def test_numbered_subheading(self):
        for marker in ["1、", "①", "（一）", "**1.** "]:
            with self.subTest(marker=marker):
                self.assertIn("G2", self.rules(inspect_text(article("## " + marker + "检查\n正常正文。"))))

    def test_numbered_table(self):
        result = inspect_text(article("| 序号 | 项目 |\n| --- | --- |\n| 1 | 检查 |"))
        self.assertIn("G2", self.rules(result))
        self.assertEqual(next(x["line"] for x in result["hard"] if x["rule"] == "G2"), 5)

    def test_table_without_sequence(self):
        self.assertNotIn("G2", self.rules(inspect_text(article("| 项目 | 比例 |\n| --- | --- |\n| 检查 | 3.5% |"))))

    def test_table_numeric_data_not_sequence(self):
        result = inspect_text(article("| 检查项目 | 人数 |\n| --- | --- |\n| 检查 | 3 |"))
        self.assertNotIn("G2", self.rules(result))

    def test_ambiguous_table_number_requires_review(self):
        result = inspect_text(article("| 1 | 检查 |"))
        self.assertIn("表格序号", self.rules(result, "review"))

    def test_chinese_ordered_steps(self):
        for value in ["第一步检查。", "第二点记录。", "第三项记录。"]:
            with self.subTest(value=value):
                self.assertIn("G2", self.rules(inspect_text(article(value))))

    def test_medical_and_date_numbers(self):
        for value in ["3.5%的人群。", "1型糖尿病。", "第一胎需要关注。", "2026年进行检查。", "日期2026.11.12记录。", "2026-11-12记录。", "３．５％人群。"]:
            with self.subTest(value=value):
                self.assertNotIn("G2", self.rules(inspect_text(article(value))))

    def test_main_heading_numbers_not_sequence(self):
        self.assertNotIn("G2", self.rules(inspect_text(article(title="1、健康记录"))))

    def test_main_title_first_person(self):
        result = inspect_text(article(title="我的健康记录"))
        self.assertIn("W1", self.rules(result))
        self.assertEqual(next(x["line"] for x in result["hard"] if x["rule"] == "W1"), 1)

    def test_candidate_title_first_person(self):
        text = "## 候选标题\n1. 我的健康记录\n# 健康记录\n## 正文\n正常正文。"
        result = inspect_text(text)
        self.assertIn("W1", self.rules(result))
        self.assertNotIn("G2", self.rules(result))
        self.assertEqual(next(x["line"] for x in result["hard"] if x["rule"] == "W1"), 2)

    def test_alternative_first_person(self):
        for value in ["咱们来聊聊。", "笔者认为需要记录。", "俺觉得可以。"]:
            with self.subTest(value=value):
                self.assertIn("W1", self.rules(inspect_text(article(value))))

    def test_five_title_section(self):
        text = "## 5版标题\n1. 我的健康记录\n# 健康记录\n\n正常正文。"
        self.assertIn("W1", self.rules(inspect_text(text)))

    def test_paragraph_over_80_warns(self):
        result = inspect_text(article("字" * 81))
        self.assertIn("W3", self.rules(result, "warn"))

    def test_non_narrative_me_words(self):
        result = inspect_text(article("自我管理。我院、我市、我校进行记录。"))
        self.assertNotIn("W1", self.rules(result))

    def test_first_person_narration(self):
        for value in ["我认为需要关注。", "我们继续观察。", "我所理解的记录。", "我行业经验有限。", "自我管理后，我记录变化。"]:
            with self.subTest(value=value):
                self.assertIn("W1", self.rules(inspect_text(article(value))))

    def test_quoted_me_requires_review(self):
        for value in ['患者说：“我很疲惫。”', '“我很疲惫。”', '患者说："我们会记录。"', '> 我很疲惫。']:
            with self.subTest(value=value):
                result = inspect_text(article(value))
                self.assertNotIn("W1", self.rules(result))
                self.assertIn("W1", self.rules(result, "review"))
                self.assertEqual(result["status"], "review_required")

    def test_multiline_quoted_me(self):
        result = inspect_text(article("患者说：“情况稳定，\n我继续记录。”"))
        self.assertNotIn("W1", self.rules(result))
        self.assertIn("W1", self.rules(result, "review"))

    def test_unquoted_me_after_quote(self):
        result = inspect_text(article("患者说：“我很累。”我记下了。"))
        self.assertIn("W1", self.rules(result))
        self.assertIn("W1", self.rules(result, "review"))

    def test_all_r1_patterns(self):
        for value in ["不是甲而是乙。", "不是甲，是乙。", "不是甲是乙。", "不会消失但会减少。", "不会消失，而是变化。", "听着简单，其实困难。", "看着简单其实困难。", "先别急。", "说白了只是记录。", "换句话说只要记录。", "翻成日常的话就是记录。", "真正重要的是记录。", "与其说记录不如说提醒。", "值得注意的是变化。", "不难发现变化。", "众所周知需要记录。", "事实上需要记录。", "接下来我们看看记录。", "让我们继续观察。"]:
            with self.subTest(value=value):
                self.assertIn("R1", self.rules(inspect_text(article(value))))

    def test_this_means_allowed(self):
        self.assertNotIn("R1", self.rules(inspect_text(article("这意味着需要观察。"))))

    def test_plain_actually_and_advice_only_warn(self):
        result = inspect_text(article("其实情况稳定。建议：继续记录。"))
        self.assertFalse(result["hard"])
        self.assertEqual(sum(x["rule"] == "措辞提示" for x in result["warn"]), 2)

    def test_defaults_are_warnings(self):
        result = inspect_text(article())
        self.assertFalse(result["hard"])
        self.assertEqual(sum(x["rule"] == "STRUCTURE" for x in result["warn"]), 2)

    def test_configurable_counts(self):
        result = inspect_text(article("## 记录\n**重点**内容。"), subheads=1, bold_min=1, bold_max=1)
        self.assertNotIn("STRUCTURE", self.rules(result, "warn"))

    def test_title_bold_excluded(self):
        result = inspect_text(article("**正文**。", "**标题**"))
        self.assertEqual(result["metrics"]["bold"], 1)

    def test_missing_title_is_error(self):
        self.assertIn("STRUCTURE", self.rules(inspect_text("正文内容。")))

    def test_multiple_titles_is_error(self):
        self.assertIn("STRUCTURE", self.rules(inspect_text("# 标题甲\n内容。\n# 标题乙\n内容。")))

    def test_empty_body_is_error(self):
        for text in ["", "# 标题", "# 标题\n## 小标题\n---", "# 标题\n## 参考来源\n[1] 来源"]:
            with self.subTest(text=text):
                self.assertTrue(any(x["message"] == "无有效正文" for x in inspect_text(text)["hard"]))

    def test_semantic_checks_are_manual(self):
        result = inspect_text(article("## 结语\n据相关材料报道，这话说得真好。"))
        self.assertFalse(result["hard"])
        self.assertTrue(result["review"])

    def test_images_do_not_affect_result(self):
        before = inspect_text(article())
        after = inspect_text(article() + "![示意图](image.png)\n")
        self.assertEqual(before["hard"], after["hard"])
        self.assertFalse(any("图片" in x["message"] for x in after["warn"]))

    def test_api_bad_parameters(self):
        for args in [{"subheads": -1}, {"bold_min": 9, "bold_max": 8}, {"subheads": True}]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                inspect_text(article(), **args)
        with self.assertRaises(ValueError):
            inspect_text(None)

    def test_cli_exit_codes_json_and_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "稿件.md"
            for content, expected in [(article(), 0), (article("我认为。"), 1)]:
                path.write_text(content, encoding="utf-8")
                before = path.stat().st_mtime_ns
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = main([str(path), "--json"])
                self.assertEqual(code, expected)
                report = json.loads(output.getvalue())
                self.assertTrue({"status", "hard", "warn", "review", "metrics"} <= report.keys())
                self.assertEqual(path.read_text(encoding="utf-8"), content)
                self.assertEqual(path.stat().st_mtime_ns, before)

    def test_cli_input_errors_json(self):
        for args in [["/not-existing-preflight-input.md", "--json"], ["--json"], ["x", "--subheads", "abc", "--json"]]:
            with self.subTest(args=args):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = main(args)
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(output.getvalue())["status"], "input_error")

    def test_cli_invalid_utf8(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.md"
            path.write_bytes(b"\xff")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(path), "--json"]), 2)

    def test_cli_no_publish_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "稿件.md"
            path.write_text(article(), encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main([str(path)]), 0)
            self.assertIn("不代表可发布", output.getvalue())
            self.assertNotIn("AI率", output.getvalue())


if __name__ == "__main__":
    unittest.main()
