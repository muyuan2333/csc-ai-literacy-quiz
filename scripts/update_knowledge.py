#!/usr/bin/env python3
"""Refresh the bundled knowledge base from the public competition website API.

Usage:
    python scripts/update_knowledge.py

Writes:
    references/knowledge.md  full text of all knowledge modules
    references/index.md      quick index of sample questions and answers
"""

import json
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

KIND = "csc2025"
GATEWAY = "https://jsgateway.zhixinst.com"
CATEGORIES_API = GATEWAY + "/SCC/Website/GetParentList"
MODULES_API = GATEWAY + "/SCC/Website/GetKnowledgeList"

HERE = Path(__file__).resolve().parent
REFS = HERE.parent / "references"


class TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
             "blockquote", "br", "section", "table"}
    SKIP = {"script", "style"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self.SKIP:
            self.skip_depth += 1
        if tag == "img":
            alt = attrs.get("alt") or ""
            src = attrs.get("src") or ""
            self.parts.append("[图片%s]" % (": " + alt if alt else (" " + src if src else "")))

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip_depth:
            self.parts.append(data)

    def text(self):
        raw = re.sub(r"[ \t\xa0]+", " ", "".join(self.parts))
        lines = [re.sub(r" +", " ", ln).strip() for ln in raw.split("\n")]
        out = []
        for line in lines:
            if line:
                out.append(line)
            elif out and out[-1] != "":
                out.append("")
        while out and out[-1] == "":
            out.pop()
        return "\n".join(out)


def clean(html):
    if not html:
        return ""
    parser = TextExtractor()
    parser.feed(html)
    return parser.text()


def fetch(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://js.zhixinst.com/"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def compact(text):
    return "\n".join(line for line in (l.strip() for l in text.splitlines()) if line)


def extract_qa(text):
    """Return list of (question, answer, analysis) from one module's cleaned text."""
    blocks = re.split(r"(?m)^☆\s*", text)
    result = []
    for block in blocks:
        if not block.startswith("样题"):
            continue
        m_q = re.search(r"样题\d*[^\n：:]*[：:]\s*(.*?)(?=正确答案[：:]|\Z)", block, re.S)
        m_a = re.search(r"正确答案[：:]\s*([^\n]+)", block)
        m_e = re.search(r"答案解析[：:]\s*(.*)", block, re.S)
        if not (m_q and m_a):
            continue
        result.append((compact(m_q.group(1)), m_a.group(1).strip(),
                       compact(m_e.group(1)) if m_e else ""))
    return result


def main():
    REFS.mkdir(parents=True, exist_ok=True)
    cats = fetch(CATEGORIES_API + "?kind=" + KIND)["data"]
    items = fetch(MODULES_API + "?kind=" + KIND)["data"]
    cat_names = {c["id"]: c["name"] for c in cats}
    by_cat = {}
    for item in items:
        by_cat.setdefault(item["categoryid"], []).append(item)
    for group in by_cat.values():
        group.sort(key=lambda x: x.get("sort") or 0)

    knowledge = [
        "# 2026年大学生AI+信息素养大赛 — 命题范围（知识点）",
        "",
        "> 来源页面：https://csc.xxsuyang.com/Knowledge",
        "> 数据接口：%s?kind=%s 与 %s?kind=%s" % (CATEGORIES_API, KIND, MODULES_API, KIND),
        "> 知识模块数：%d，分类数：%d" % (len(items), len(cats)),
        "",
    ]
    index = [
        "# 样题答案索引",
        "",
        "> 共 %d 个知识模块。问题在 references/knowledge.md 中按同名标题展开。" % len(items),
        "> 检索脚本：scripts/answer_lookup.py",
        "",
    ]
    qa_count = 0
    for cat in cats:
        knowledge += ["## %s" % cat["name"], ""]
        for item in by_cat.get(cat["id"], []):
            title = item.get("title") or ""
            body = clean(item.get("content"))
            knowledge += ["### %s" % title, "", body or "（暂无正文）", ""]
            if item.get("updatetime"):
                knowledge += ["> 更新时间：%s" % item["updatetime"], ""]
            index += ["## %s · %s" % (cat["name"], title), ""]
            for q, a, e in extract_qa(body):
                qa_count += 1
                index += [
                    "### Q%03d" % qa_count,
                    "题目：%s" % q,
                    "正确答案：%s" % a,
                    "解析：%s" % e,
                    "来源：%s" % title,
                    "",
                ]

    knowledge_text = re.sub(r"\n{4,}", "\n\n\n", "\n".join(knowledge))
    (REFS / "knowledge.md").write_text(knowledge_text, encoding="utf-8")
    (REFS / "index.md").write_text("\n".join(index), encoding="utf-8")
    print("knowledge.md: %d chars; index.md: %d chars; %d Q&A" %
          (len(knowledge_text), len("\n".join(index)), qa_count))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # pragma: no cover
        print("update failed: %r" % exc, file=sys.stderr)
        raise
