#!/usr/bin/env python3
"""Look up a competition question in the bundled knowledge base.

Usage:
    python scripts/answer_lookup.py "题干文本" [--top 3] [--json]
    python scripts/answer_lookup.py --list-modules

Exit status is always 0 so the caller can read the JSON result.
"""

import argparse
from difflib import SequenceMatcher
import html
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFS = HERE.parent / "references"
INDEX = REFS / "index.md"
KNOWLEDGE = REFS / "knowledge.md"

STOP = {
    "请问", "下列", "以下", "哪个", "哪些", "包括", "正确", "答案", "题目", "解析",
    "来源", "知识", "模块", "单选", "多选", "判断", "填空", "这个", "一个", "我们",
    "可以", "关于", "根据", "需要", "是否", "以及", "其中", "的是", "进行", "使用",
    "什么", "为什么", "如何", "下列哪个", "选项", "选择", "下列哪项", "信息素养",
}


def terms(text):
    """Extract Chinese 2/3-grams plus Latin words and long numbers."""
    text = html.unescape(text or "")
    out = set()
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for n in (2, 3):
            for i in range(len(seg) - n + 1):
                gram = seg[i:i + n]
                if gram not in STOP:
                    out.add(gram)
    for word in re.findall(r"[a-z][a-z0-9+#.\-]{1,}", text.lower()):
        out.add(word)
    for num in re.findall(r"\d{2,}", text):
        out.add(num)
    return out


def score_text(text, query_terms):
    return sum(1 for t in query_terms if t in text)


def idf_weights(mods, query_terms):
    """Downweight generic terms such as 检索 that appear in most modules."""
    total = max(1, len(mods))
    weights = {}
    for term in query_terms:
        df = sum(1 for m in mods if term in "\n".join(m["body"]))
        weights[term] = 1.0 + __import__("math").log(1.0 + total / (1 + df))
    return weights


def weighted_score(text, query_terms, weights):
    return sum(weights.get(t, 1.0) for t in query_terms if t in text)


def parse_index(text):
    entries = []
    current_module = ""
    current_q = None
    for line in text.splitlines():
        if line.startswith("## "):
            current_module = line[3:].strip()
            continue
        if line.startswith("### Q"):
            if current_q:
                current_q.pop("_in_question", None)
                entries.append(current_q)
            current_q = {"source": current_module, "question": "", "answer": "",
                         "analysis": "", "qid": line[4:].strip(), "_in_question": False}
            continue
        if current_q is None:
            continue
        if line.startswith("题目："):
            current_q["question"] += line[3:]
            current_q["_in_question"] = True
        elif line.startswith("正确答案："):
            current_q["answer"] += line[5:]
            current_q["_in_question"] = False
        elif line.startswith("解析："):
            current_q["analysis"] += line[3:]
        elif current_q["_in_question"] and line.strip():
            current_q["question"] += "\n" + line.strip()
    if current_q:
        current_q.pop("_in_question", None)
        entries.append(current_q)
    return entries


def normalized(text):
    return "".join(re.findall(r"[\u4e00-\u9fffa-z0-9]+", text.lower()))


def split_options(text):
    """Return stem and letter-to-option mapping for ordinary A-D quiz options."""
    markers = list(re.finditer(r"(?<![A-Za-z0-9])([A-D])\s*[、.．:：]\s*", text))
    if not markers or markers[0].group(1) != "A":
        return text, {}
    options = {}
    for i, marker in enumerate(markers):
        letter = marker.group(1)
        if letter in options:
            return text, {}
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        options[letter] = normalized(text[marker.end():end])
    return text[:markers[0].start()], options


def same_sample_question(query, sample):
    query_stem, query_options = split_options(query)
    sample_stem, sample_options = split_options(sample)
    if not query_options or not sample_options or query_options != sample_options:
        return False
    return SequenceMatcher(None, normalized(query_stem), normalized(sample_stem)).ratio() >= 0.88


def parse_modules(text):
    modules = []
    current = None
    for line in text.splitlines():
        if line.startswith("### "):
            if current:
                modules.append(current)
            current = {"title": line[4:].strip(), "body": []}
        elif current:
            current["body"].append(line)
    if current:
        modules.append(current)
    return modules


def top_lines(body, query_terms, weights, limit=4):
    scored = []
    for line in body:
        line = line.strip()
        if not line or line.startswith(">"):
            continue
        s = weighted_score(line, query_terms, weights)
        if s:
            scored.append((s, line))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, line in scored:
        if line not in out:
            out.append(line[:500])
        if len(out) >= limit:
            break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", default="")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--list-modules", action="store_true")
    args = ap.parse_args()

    knowledge = KNOWLEDGE.read_text(encoding="utf-8")
    index_text = INDEX.read_text(encoding="utf-8")

    if args.list_modules:
        for m in parse_modules(knowledge):
            print(m["title"])
        return

    if not args.question.strip():
        print("provide a question, or use --list-modules", file=sys.stderr)
        sys.exit(2)

    qterms = terms(args.question)
    if not qterms:
        print("question contains no searchable terms", file=sys.stderr)
        sys.exit(2)

    matched = []
    for entry in parse_index(index_text):
        q_score = score_text(entry["question"], qterms)
        if not q_score:
            continue
        entry_terms = terms(entry["question"])
        overlap = len(qterms & entry_terms) / max(1, len(qterms | entry_terms))
        score = q_score * 5 + score_text(entry["analysis"], qterms) + overlap * 20
        if score >= 8:
            matched.append((score, entry))
    matched.sort(key=lambda x: -x[0])

    all_mods = parse_modules(knowledge)
    weights = idf_weights(all_mods, qterms)
    modules = []
    for mod in all_mods:
        body = "\n".join(mod["body"])
        s = weighted_score(body, qterms, weights)
        if not s:
            continue
        urls = re.findall(r"https?://[^\s<>\u3000。；，、）)\]]+", body)
        urls = [u for u in urls
                if not re.search(r"\.(png|jpe?g|gif|webp|svg|ico|css|js)(\?|$)", u, re.I)]
        modules.append({
            "title": mod["title"],
            "score": round(s, 1),
            "excerpts": top_lines(mod["body"], qterms, weights),
            "urls": list(dict.fromkeys(urls))[:5],
        })
    modules.sort(key=lambda x: -x["score"])
    modules = modules[:args.top]

    best = matched[0][0] if matched else 0
    status = "exact" if best >= 18 and same_sample_question(args.question, matched[0][1]["question"]) else ("related" if matched or modules else "none")

    plan = []
    for mod in modules:
        plan.append("查阅 references/knowledge.md 的《%s》：对照『具体要求 / 学习指导及备赛建议 / 样题』原文。" % mod["title"])
        if mod["urls"]:
            plan.append("优先核实原文来源：%s" % "、".join(mod["urls"][:3]))
        else:
            plan.append("按题眼词（%s）到该模块对应的官网/数据库检索，核对页面原文后再作答。" %
                        "、".join(sorted(qterms)[:6]))
    if status != "exact":
        plan.append("读取 references/search-playbooks.md 中对应题型的指引；候选样题答案不可直接套用到变体选项。")
        plan.append("先快速打开权威来源核实选项；约 20–30 秒无决定性证据时先给可操作路径并继续查。只记录实际打开的来源与核实结果，无法确认时不得猜测。")

    result = {
        "status": status,
        "query_terms": sorted(qterms)[:30],
        "matched_questions": [
            {"answer": e["answer"], "question": e["question"][:800],
             "analysis": e["analysis"][:1200], "source": e["source"], "score": round(s, 1)}
            for s, e in matched[:args.top]
        ],
        "related_modules": modules,
        "lookup_plan": plan,
        "files": {"knowledge": str(KNOWLEDGE), "index": str(INDEX)},
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
