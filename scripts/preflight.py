#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""好伴AI 稿件只读预检 v2.2.0。

inspect_text(text, subheads=3, bold_min=6, bold_max=8, partial=False) 返回结构化报告。
默认检查完整稿；--partial 跳过完整稿结构、统计目标提示和结尾初筛。
结尾仅为末尾至多三段的候选，句末标点与互动词不能证明语义合格。
退出码：0 无机器硬错误、语义待核；1 有机器硬错误；2 输入错误。
不修改稿件，不检查图片，不估算 AI 率，机器检测不代表可以发布。
"""
import argparse
import json
import re
import sys
from pathlib import Path

VERSION = "2.2.0"
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
END_NAMES = {"文末来源", "参考来源", "参考资料", "来源", "交付包", "交付说明", "自检报告", "自检说明", "质检报告", "多平台配套文案", "配套文案"}
META_NAMES = END_NAMES | {"正文", "标题备选", "候选标题", "标题候选", "选题评估", "标题方案"}
CANDIDATE_NAMES = {"标题备选", "候选标题", "标题候选", "标题方案", "5版标题", "5 版标题", "五版标题", "标题清单"}
META_NAMES |= CANDIDATE_NAMES
BANNED_HEADINGS = {"写在最后", "写在前面", "结语", "尾声", "最后说两句", "划重点", "小结"}
# 不跨句号或空段；允许同一自然段中的 Markdown 软换行。
SPAN = r"(?:(?!\n\s*\n)[^。！？!?]){0,100}?"
R1_PATTERNS = [
    ("不是…而是/是", re.compile(r"不是" + SPAN + r"(?:而是|(?<![不就还总])是)")),
    ("不会…但会/而是", re.compile(r"不会" + SPAN + r"(?:但\s*会|而是)")),
    ("听着/看着…其实", re.compile(r"(?:听着|看着)" + SPAN + r"其实")),
    ("先别急", re.compile(r"先别急")),
    ("解释套话", re.compile(r"说白了|换句话说|翻成" + SPAN + r"的话")),
    ("伪金句", re.compile(r"真正" + SPAN + r"的是|与其说" + SPAN + r"不如说")),
    ("固定导读", re.compile(r"值得注意的是|不难发现|众所周知|事实上")),
    ("带领式导读", re.compile(r"接下来\s*我们\s*看看|让我们")),
]
CN_NUM = "一二三四五六七八九十百零〇两"
NUMBER = rf"(?:\d{{1,3}}|[{CN_NUM}]+|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ]+)"
SEQUENCE = re.compile(
    rf"[①-⑳㉑-㉟㊱-㊿❶-❿]|[（(]\s*{NUMBER}\s*[）)]|"
    rf"[\[【]\s*\d{{1,3}}\s*[\]】]|"
    rf"(?<![\d.．]){NUMBER}\s*、|"
    rf"(?<![\d.．])\d{{1,3}}\s*[.．](?!\d)|"
    rf"(?<![\d.．]){NUMBER}\s*[)）]|"
    rf"第[{CN_NUM}]+\s*(?:[、，,：:]|步|点|项|条)"
)
FIRST_PERSON = re.compile(r"(?<!自)我(?!国|院|市|省|校|司|厂|县|区|镇|村|方|局|公司|单位|机构)|咱们|咱(?=的|家|认为|觉得)|俺们|俺(?=的|家|认为|觉得)|鄙人|笔者")
QUOTE_PAIRS = {"“": "”", "‘": "’", "「": "」", "『": "』", '"': '"', "'": "'"}


def _heading(line):
    match = HEADING.fullmatch(line)
    return (len(match[1]), match[2].strip()) if match else (0, "")


def _section(line):
    level, name = _heading(line)
    # 只接受独占整行的标签；允许标题、加粗及内外冒号，不匹配正文提及。
    label = (name if level else line.strip()).rstrip("：:").strip()
    return re.sub(r"^(?:\*\*|__)(.*?)(?:\*\*|__)$", r"\1", label).rstrip("：:").strip()


def _extract(lines):
    wrapper = next((i for i, line in enumerate(lines) if _heading(line)[1] == "正文"), None)
    if wrapper is not None:
        start = wrapper + 1
    else:
        start = next((i for i, line in enumerate(lines)
                      if _heading(line)[0] == 1 and _heading(line)[1] not in META_NAMES), 0)
    end = next((i for i in range(start, len(lines)) if _section(lines[i]) in END_NAMES), len(lines))
    body = [(i + 1, lines[i]) for i in range(start, end)]
    titles = [(n, line) for n, line in body if _heading(line)[0] == 1
              and _heading(line)[1] not in META_NAMES]
    if wrapper is not None:
        titles = [(i + 1, lines[i]) for i in range(wrapper)
                  if _heading(lines[i])[0] == 1 and _heading(lines[i])[1] not in META_NAMES] + titles
    candidates = []
    in_candidates = False
    for i, line in enumerate(lines[:start]):
        level, name = _heading(line)
        if level:
            in_candidates = name in CANDIDATE_NAMES
        if in_candidates or re.match(r"^\s*(?:候选标题|标题备选|标题[一二三四五1-5])\s*[：:]", line):
            candidates.append((i + 1, line))
    return body, titles, candidates, wrapper is not None


def _item(rule, message, line=None, text=None):
    item = {"rule": rule, "message": message}
    if line is not None:
        item["line"] = line
    if text is not None:
        item["text"] = text[:120]
    return item


def _quote_ranges(text):
    stack = []
    ranges = []
    for i, char in enumerate(text):
        if stack and char == stack[-1][1]:
            start, _ = stack.pop()
            ranges.append((start, i))
        elif char in QUOTE_PAIRS:
            stack.append((i, QUOTE_PAIRS[char]))
    # 引号未闭合也不能推断说话人，仍送人工复核。
    ranges.extend((start, len(text)) for start, _ in stack)
    return ranges


def _ending_candidate(body):
    """只定位末节尾部候选；不推断无标题结尾的真实语义边界。"""
    blocks = []
    current = []
    for n, line in body:
        if _heading(line)[0]:
            blocks = []
            current = []
        elif not line.strip():
            if current:
                blocks.append(current)
                current = []
        elif not re.fullmatch(r"\s*(?:!\[[^\]]*\]\([^)]*\)|<!--.*?-->|---+)\s*", line):
            current.append((n, line.strip()))
    if current:
        blocks.append(current)
    return blocks[-3:]


def inspect_text(text, subheads=3, bold_min=6, bold_max=8, partial=False):
    """返回 hard/warn/review 与原稿行号；无硬错误时仍需人工核稿。"""
    if not isinstance(text, str):
        raise ValueError("text 必须为字符串")
    if type(partial) is not bool:
        raise ValueError("partial 必须为布尔值")
    if any(type(value) is not int or value < 0 for value in (subheads, bold_min, bold_max)):
        raise ValueError("结构参数必须为非负整数")
    if bold_min > bold_max:
        raise ValueError("bold-min 不得大于 bold-max")
    lines = text.splitlines()
    body, titles, candidates, wrapped = _extract(lines)
    result = {"version": VERSION, "status": "review_required", "hard": [], "warn": [], "review": [], "metrics": {}}
    hard, warn, review = result["hard"], result["warn"], result["review"]
    if not partial and len(titles) != 1:
        hard.append(_item("STRUCTURE", f"有效主标题数量为 {len(titles)}，应为 1"))
    prose = [(n, line) for n, line in body if not _heading(line)[0]]
    meaningful = [line for _, line in prose if re.search(r"[\u4e00-\u9fffA-Za-z]", line)
                  and not re.fullmatch(r"\s*(?:!\[[^\]]*\]\([^)]*\)|<!--.*?-->)\s*", line)]
    if not meaningful and not partial:
        hard.append(_item("STRUCTURE", "无有效正文"))
    if partial and not re.search(r"[\u4e00-\u9fffA-Za-z]", text):
        hard.append(_item("STRUCTURE", "无有效局部内容"))

    subhead_lines = [(n, line) for n, line in body if _heading(line)[0] >= 2]
    bold_text = "\n".join(line for _, line in prose)
    bold_count = len(re.findall(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__", bold_text))
    if not partial and len(subhead_lines) != subheads:
        warn.append(_item("STRUCTURE", f"小标题 {len(subhead_lines)} 个，建议 {subheads} 个"))
    if not partial and not bold_min <= bold_count <= bold_max:
        warn.append(_item("STRUCTURE", f"正文加粗 {bold_count} 处，建议 {bold_min}–{bold_max} 处"))

    table_sequence_columns = set()
    for n, line in body:
        level, heading = _heading(line)
        if level == 1:
            continue
        plain = re.sub(r"\*\*|__", "", heading if level else line).strip()
        seq = SEQUENCE.search(plain)
        bullet = re.match(r"^(?:[-+*]|[•·▪◦])\s+\S", plain)
        table_seq = None
        if "|" in plain:
            cells = [cell.strip() for cell in plain.strip("|").split("|")]
            if any(cell in {"序号", "编号", "次序", "序"} for cell in cells):
                table_sequence_columns = {i for i, cell in enumerate(cells) if cell in {"序号", "编号", "次序", "序"}}
            table_seq = next((cell for i, cell in enumerate(cells)
                              if i in table_sequence_columns and re.fullmatch(NUMBER, cell)), None)
            if not table_sequence_columns and cells and re.fullmatch(NUMBER, cells[0]):
                review.append(_item("表格序号", "首列为数字但缺少序号表头，人工区分数据与排列序号", n, line))
        else:
            table_sequence_columns = set()
        if seq or bullet or table_seq:
            hard.append(_item("G2", "正文/小标题含排列标记或表格序号，改用自然段", n, line))
        if heading in BANNED_HEADINGS:
            review.append(_item("中性小标题", "小标题可能缺少具体信息，请人工核对中性与内容对应关系", n, heading))

    # 保留空行和原始行号，R1 支持同段软换行。
    scan_lines = ["" for _ in lines]
    for n, line in body:
        scan_lines[n - 1] = "" if _heading(line)[0] == 1 else line
    scan = "\n".join(scan_lines)
    for name, pattern in R1_PATTERNS:
        for match in pattern.finditer(scan):
            hard.append(_item("R1", name, scan.count("\n", 0, match.start()) + 1, match[0]))
    for pattern, message in [(r"其实", "普通“其实”仅提示，人工判断是否必要"),
                             (r"(?:建议|记住|注意|提醒)[：:]", "提示语冒号仅提示，不自动判错")]:
        for match in re.finditer(pattern, scan):
            warn.append(_item("措辞提示", message, scan.count("\n", 0, match.start()) + 1, match[0]))

    selected = dict(body + titles + candidates)
    person_lines = [selected.get(n + 1, "") for n in range(len(lines))]
    person_text = "\n".join(person_lines)
    quotes = _quote_ranges(person_text)
    person_count = 0
    for match in FIRST_PERSON.finditer(person_text):
        person_count += 1
        n = person_text.count("\n", 0, match.start()) + 1
        quoted = any(start < match.start() < end for start, end in quotes)
        quoted = quoted or bool(re.match(r"^\s*>", person_lines[n - 1]))
        if quoted:
            review.append(_item("W1", "引语含第一人称：人工确认说话人、出处及是否为作者自述，不自动豁免", n, person_lines[n - 1]))
        else:
            hard.append(_item("W1", "正文或标题出现第一人称叙事", n, person_lines[n - 1]))

    paragraphs = []
    current = []
    for _, line in body:
        if not line.strip() or _heading(line)[0]:
            if current:
                paragraphs.append("".join(current))
                current = []
        else:
            current.append(line.strip())
    if current:
        paragraphs.append("".join(current))
    lengths = [len(re.sub(r"\*\*|__", "", p)) for p in paragraphs]
    if lengths and max(lengths) > 80:
        warn.append(_item("W3", f"最长自然段 {max(lengths)} 字，建议检查手机阅读体验"))
    ending = {"checked": not partial, "candidate_start_line": None,
              "candidate_sentences": None, "interaction_keyword_found": None}
    if partial:
        review.append(_item("检查范围", "局部模式：跳过完整稿标题/正文结构、数量目标及结尾要求；工作材料编号须人工区分，事实安全仍需审核"))
    else:
        blocks = _ending_candidate(body)
        candidate = "\n\n".join("".join(line for _, line in block) for block in blocks)
        plain_ending = re.sub(r"\*\*|__", "", candidate)
        sentences = [part for part in re.findall(r"[^。！？!?]+[。！？!?]+", plain_ending)
                     if re.search(r"[\u4e00-\u9fffA-Za-z]", part)]
        interaction = bool(re.search(r"留言|评论|收藏|转发|分享|交流|讨论|告诉|欢迎.{0,12}(?:说|聊|谈)", plain_ending))
        ending.update(candidate_start_line=blocks[0][0][0] if blocks else None,
                      candidate_sentences=len(sentences), interaction_keyword_found=interaction)
        if len(sentences) < 3:
            warn.append(_item("结尾句数", f"末尾候选仅识别 {len(sentences)} 句；完整稿应至少三句，人工确认真实结尾边界", ending["candidate_start_line"]))
        if not interaction:
            warn.append(_item("结尾互动", "末尾候选未命中互动词；人工确认是否有与主题同向的自然互动", ending["candidate_start_line"]))
        if re.search(r"问问好伴\s*AI[。！？!?\s”’]*$", plain_ending, re.I):
            warn.append(_item("品牌位置", "候选以品牌短问答结束；应移到相关场景并在其后完成三句最终收束", ending["candidate_start_line"]))
        review.append(_item("结尾语义", "仅截取末节最后至多三段，以句末标点和互动词初筛；可能混入主体或遗漏结尾，也不能判断否定、引语、回扣主题、日常行动、无标题边界及单一互动方向。命中或句数达标不代表合格"))
    review.extend([
        _item("中性与语义", "人工核对标题、小标题中性、叙事视角与语义；机器不能判定可发布"),
        _item("引用", "人工核对引用说话人、出处、转述准确性及是否夹带评价"),
        _item("医学真实性", "涉及医学时人工核对证据、数据、适用人群及建议安全性；脚本不验证事实"),
    ])
    result["metrics"] = {
        "scope": "partial" if partial else "full", "ending": ending,
        "wrapped": wrapped, "h1": len(titles), "subheads": len(subhead_lines), "bold": bold_count,
        "paragraphs": len(paragraphs), "paragraph_avg_chars": round(sum(lengths) / len(lengths), 1) if lengths else 0,
        "paragraph_max_chars": max(lengths, default=0),
        "body_chinese_chars": len(re.findall(r"[\u4e00-\u9fff]", bold_text)),
        "first_person_hits": person_count, "sequence_hits": sum(item["rule"] == "G2" for item in hard),
        "body_start_line": body[0][0] if body else None, "body_end_line": body[-1][0] if body else None,
    }
    result["status"] = "hard_errors" if hard else "review_required"
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = _Parser(description=__doc__)
    parser.add_argument("file", help="UTF-8 Markdown 稿件路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    parser.add_argument("--subheads", type=int, default=3)
    parser.add_argument("--bold-min", type=int, default=6)
    parser.add_argument("--bold-max", type=int, default=8)
    parser.add_argument("--partial", action="store_true", help="局部检查：跳过完整稿结构、数量目标和结尾要求，保留适用词法初筛")
    parser.add_argument("--version", action="version", version=VERSION)
    try:
        args = parser.parse_args(argv)
        text = Path(args.file).read_text(encoding="utf-8-sig")
        result = inspect_text(text, args.subheads, args.bold_min, args.bold_max, partial=args.partial)
    except (OSError, UnicodeError, ValueError) as error:
        result = {"version": VERSION, "status": "input_error", "hard": [], "warn": [],
                  "review": [], "metrics": {}, "error": str(error)}
        if "--json" in argv:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"输入错误：{error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"预检 v{VERSION}｜机器硬错误 {len(result['hard'])}｜提示 {len(result['warn'])}｜人工复核 {len(result['review'])}")
        for key, label in [("hard", "硬错误"), ("warn", "提示"), ("review", "人工复核")]:
            for item in result[key]:
                location = f"第{item['line']}行 " if "line" in item else ""
                print(f"[{label}/{item['rule']}] {location}{item['message']}")
        print("结论：" + ("存在机器硬错误；" if result["hard"] else "没有机器硬错误；") + "语义与事实仍待人工核对，不代表可发布。")
    return 1 if result["hard"] else 0


if __name__ == "__main__":
    sys.exit(main())
