"""Build and audit a self-contained course map. All asset paths are relative to this skill."""
import argparse
import base64
import json
import os
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import pypdfium2 as pdf

TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "map.html"


def require(test, message):
    if not test:
        raise ValueError(message)


def unique_pairs(pairs):
    obj = {}
    for k, v in pairs:
        require(k not in obj, f"重复字段或同名分支 {k}")
        obj[k] = v
    return obj


def pages(value, n):
    result = []
    for part in str(value).replace("–", "-").split(","):
        m = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
        require(m, f"页码格式错误 {value}")
        a, b = int(m[1]), int(m[2] or m[1])
        require(1 <= a <= b <= n, f"页码越界 {part}，PDF 共 {n} 页")
        result.extend(range(a, b + 1))
    require(result == sorted(set(result)), f"页码应递增且无重复 {value}")
    return result


def ranges(nums):
    nums = sorted(set(nums))
    parts = []
    i = 0
    while i < len(nums):
        a = b = nums[i]
        i += 1
        while i < len(nums) and nums[i] == b + 1:
            b = nums[i]
            i += 1
        parts.append(str(a) if a == b else f"{a}–{b}")
    return "、".join(parts) or "无"


def inspect(args):
    for file in args.pdf:
        with pdf.PdfDocument(file) as doc:
            print(f"\n{file.name} | {len(doc)} 页")
            for i in pages(args.pages or f"1-{len(doc)}", len(doc)):
                page = doc[i-1]
                textpage = page.get_textpage()
                s = " ".join(textpage.get_text_bounded().split())
                print(f"{i}\t{s[:args.chars] or '〔无文本，查看原图〕'}")
                if args.preview:
                    args.preview.mkdir(parents=True, exist_ok=True)
                    image = page.render(scale=1400/page.get_width()).to_pil()
                    image.save(args.preview / f"{file.stem}-{i:04}.png")
                textpage.close()
                page.close()


def compile_plan(file, selected=None):
    plan = json.loads(file.read_text("utf-8-sig"), object_pairs_hook=unique_pairs)
    chapters, sources, questions, links = {}, {}, {}, defaultdict(list)
    data = dict(course=plan["course"], chapters=chapters, hwCounts={}, homePages={})
    summary, details = [], []
    require(plan["chapters"] and plan["course"].strip(), "缺少课程名或章节")
    if selected:
        require(set(selected) <= set(plan["chapters"]), "指定章节未在计划中登记")

    def register(key, spec):
        raw = spec["pdf"]
        paths = raw if isinstance(raw, list) else [raw]
        require(paths, f"{key} 缺少 PDF")
        sources[key] = []
        total = 0
        for name in paths:
            path = (file.parent / name).resolve()
            require(path.is_file(), f"找不到 {path}")
            with pdf.PdfDocument(path) as doc:
                sources[key].append((path, total, len(doc)))
                total += len(doc)
        return total

    for h, hw in plan.get("homework", {}).items():
        require(re.fullmatch(r"[0-9]+", h) and hw["questions"], f"检查作业编号或题单 {h}")
        n = register("H"+h, hw)
        data["hwCounts"]["H"+h] = n
        for q, spec in hw["questions"].items():
            questions[h+"."+q] = pages(spec, n)

    for k, ch in plan["chapters"].items():
        if selected and k not in selected:
            continue
        require(re.fullmatch(r"\d+(?:[.-]\d+)*", k), f"检查章号 {k}")
        title = ch["title"].strip()
        mid = (len(title)+1)//2
        center = ch.get("center", [title] if len(title) <= 5 else [title[:mid], title[mid:]])
        require(title and 1 <= len(center) <= 2 and all(line.strip() for line in center), f"检查第 {k} 章中心标题")
        n = register(k, ch)
        covered, excluded, topics = Counter(), Counter(), []
        at = [""]*(n+1)
        for reason, interval in ch.get("exclude", {}).items():
            require(reason.strip(), "排除页需要说明原因")
            excluded.update(pages(interval, n))

        def branch(tree, path):
            require(isinstance(tree, dict), f"第 {k} 章缺少分支")
            obj = {}
            for name, value in tree.items():
                require(name.strip() and name != "__proto__", f"第 {k} 章节点名无效")
                label = name
                if isinstance(value, dict):
                    require(value, f"空分支 {name}")
                    v = branch(value, path+[name])
                elif isinstance(value, str) and value.startswith("@"):
                    q = value[1:]
                    require(q in questions, f"第 {k} 章引用未知题号 {q}")
                    ids = questions[q]
                    label = f"作业 {q}　{name}"
                    data["homePages"][label] = ids
                    links[q].append(f"第 {k} 章 · "+" › ".join(path+[name]))
                    v = {"hw":q, "page":ids[0], "range":ranges(ids)}
                else:
                    v = pages(value, n)
                    covered.update(v)
                    for p in v:
                        at[p] = name
                    topics.append((v[0], " › ".join(path+[name]), ranges(v)))
                require(label not in obj, f"重复入口 {label}")
                obj[label] = v
            return obj

        require(len(ch["tree"]) == 2, f"第 {k} 章须有左右两个对象")
        tree = [branch(side, []) for side in ch["tree"]]
        counted = covered + excluded
        missing = set(range(1, n+1))-set(counted)
        duplicates = [i for i, num in counted.items() if num > 1]
        require(covered and not missing and not duplicates,
                f"第 {k} 章未覆盖 {ranges(missing)}，重复或与排除页冲突 {ranges(duplicates)}，已收录 {len(covered)} 页")
        chapters[k] = dict(title=title, center=center, count=n, tree=tree, order=sorted(covered), at=at)
        summary.append(f"| {k} {title} | {n} | {len(covered)} | {len(excluded)} | {len(topics)} |")
        details.extend(["",f"### 第 {k} 章　{title}",""])
        for path, offset, length in sources[k]:
            if len(sources[k])>1:
                details.append(f"- {offset+1}–{offset+length}　{path.name}")
        for reason, interval in ch.get("exclude", {}).items():
            details.append(f"- 排除 {interval} 页　{reason}")
        details.extend(f"- {spec}　{label}" for _, label, spec in sorted(topics))
        print(f"第 {k} 章　{len(covered)}/{n} 页，排除 {len(excluded)} 页，{len(topics)} 个入口，遗漏 0，重复 0")

    unused = set(questions)-set(links)
    require(selected or not unused, "有作业未挂接 "+", ".join(sorted(unused)))
    print(f"已检查 {len(chapters)} 章，作业题项 {len(links)}/{len(questions)}，关联入口 {sum(map(len, links.values()))}")
    report = [f"# {plan['course']} · 课件与作业核对记录","",
              "页码按 PDF 实际顺序计数。下表仅统计课件，跨章作业按题号汇总。","",
              "| 章节 | 原页 | 收录 | 排除 | 知识点入口 |","|---|---:|---:|---:|---:|",*summary]
    if questions:
        report.extend(["","## 作业题与章节","","| 题号 | 作业页 | 知识点 |","|---|---|---|"])
        for q, ids in questions.items():
            if q in links:
                report.append(f"| {q} | {ranges(ids)} | {'；'.join(links[q])} |")
    report.extend(["","## 逐章页码",*details])
    return data, sources, "\n".join(report)+"\n"


def render(job):
    path, offset, ids, dest, key = job
    with pdf.PdfDocument(path) as doc, dest.open("wb") as stream:
        for p in ids:
            page = doc[p-offset-1]
            w, h = page.get_size()
            scale = min(4800/max(w,h), 1080/h if w >= h else 1620/w)
            im = page.render(scale=scale, draw_annots=True).to_pil()
            from io import BytesIO
            buf = BytesIO()
            im.save(buf, "WEBP", quality=89, method=2)
            stream.write(f'<script type="application/octet-stream" id="p{key}_{p}">'.encode())
            stream.write(base64.b64encode(buf.getvalue()))
            stream.write(b"</script>\n")
            page.close()
    return dest


def build(data, sources, target, workers):
    import shutil
    target.parent.mkdir(parents=True, exist_ok=True)
    head, tail = TEMPLATE.read_text("utf8").split("__PAGE_DATA__")
    js = json.dumps(data, ensure_ascii=False, separators=(",",":")).replace("<", r"\u003c")
    head = head.replace("__MAP_DATA__", js)
    with TemporaryDirectory(dir=target.parent) as tmp:
        jobs = []
        for k, files in sources.items():
            order = data["chapters"][k]["order"] if k in data["chapters"] else range(1, data["hwCounts"][k]+1)
            for path, off, n in files:
                ids = [p for p in order if off < p <= off+n]
                if ids:
                    jobs.append((path, off, ids, Path(tmp)/str(len(jobs)), k))
        stage = Path(tmp)/"map.html"
        with stage.open("wb") as stream, ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
            stream.write(head.encode())
            for chunk in pool.map(render,jobs):
                with chunk.open("rb") as f:
                    shutil.copyfileobj(f, stream)
                chunk.unlink()
            stream.write(tail.encode())
        stage.replace(target)
    print(f"原页总数 {sum(len(j[2]) for j in jobs)}　{target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    view = sub.add_parser("inspect")
    view.add_argument("pdf",nargs="+",type=Path)
    view.add_argument("--pages")
    view.add_argument("--chars",type=int,default=140)
    view.add_argument("--preview",type=Path)
    for op in ("audit","build"):
        p = sub.add_parser(op)
        p.add_argument("plan",type=Path)
        if op == "audit":
            p.add_argument("--chapters",nargs="+")
        else:
            p.add_argument("html",type=Path)
            p.add_argument("--report",type=Path)
            p.add_argument("--workers",type=int,default=min(os.cpu_count() or 1,4))
    args = parser.parse_args()
    if args.action == "inspect":
        return inspect(args)
    data, sources, report = compile_plan(args.plan,getattr(args,"chapters",None))
    if args.action == "build":
        require(args.html.suffix.lower()==".html", "输出须为 .html")
        require(not args.report or args.report.suffix.lower()==".md", "核对记录须为 .md")
        build(data, sources, args.html, args.workers)
        if args.report:
            args.report.parent.mkdir(parents=True,exist_ok=True)
            args.report.write_text(report,"utf8")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as error:
        sys.exit(f"检查失败　{error}")
